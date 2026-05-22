import pytest
from datetime import datetime, timezone
import time
from fastapi.testclient import TestClient

from fastapi import FastAPI
from backend.app.api.routes.observability import router as observability_router
from backend.app.core.observability.governance import (
    GovernanceEvent,
    GovernanceObservabilityTracker,
    DASHBOARD_SCHEMA_VERSION,
)
from backend.app.core.replay.compatibility_validator import (
    ReplayCompatibilityResult,
    ReplayCompatibilityIssue,
    CompatibilityCode,
    CompatibilitySeverity,
)


@pytest.fixture
def empty_tracker():
    return GovernanceObservabilityTracker()


def test_governance_event_immutability():
    ev = GovernanceEvent(
        timestamp=time.time(),
        sector="TELECOM",
        gating_reason="ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    )
    assert ev.sector == "TELECOM"
    assert ev.admissible is True
    # Verify that it is read-only / frozen
    with pytest.raises(AttributeError):
        ev.sector = "IT"


def test_tracker_recording_result(empty_tracker):
    # Construct compatibility result with warnings
    issue = ReplayCompatibilityIssue(
        code=CompatibilityCode.UNKNOWN_GATING_REASON,
        severity=CompatibilitySeverity.WARNING,
        message="warning"
    )
    result = ReplayCompatibilityResult(
        compatible=True,
        issues=[issue]
    )

    empty_tracker.record_result(
        sector="TELECOM",
        result=result,
        gating_reason="UNKNOWN",
        policy_version="v2",
        timestamp=1000.0,
    )

    assert len(empty_tracker.events) == 1
    ev = empty_tracker.events[0]
    assert ev.timestamp == 1000.0
    assert ev.sector == "TELECOM"
    assert ev.gating_reason == "UNKNOWN"
    assert ev.integrity_state == "DEGRADED"
    assert ev.compatibility_codes == ["COMPAT_UNKNOWN_GATING_REASON"]
    assert ev.trust_score_pct == 97.0
    assert ev.weighted_trust_score_pct == 95.0
    assert ev.admissible is True
    assert ev.policy_version == "v2"


def test_tracker_aggregation_domains(empty_tracker):
    now = time.time()
    # 1. VERIFIED & Eligible
    empty_tracker.record_event(GovernanceEvent(
        timestamp=now - 10,
        sector="TELECOM",
        gating_reason="ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))
    # 2. VERIFIED & Gated (not eligible)
    empty_tracker.record_event(GovernanceEvent(
        timestamp=now - 5,
        sector="IT",
        gating_reason="OBSERVER_NOT_ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))
    # 3. DEGRADED (trust = 85.0, warning)
    empty_tracker.record_event(GovernanceEvent(
        timestamp=now - 2,
        sector="TELECOM",
        gating_reason="UNKNOWN",
        integrity_state="DEGRADED",
        compatibility_codes=["COMPAT_UNKNOWN_GATING_REASON"],
        trust_score_pct=97.0,
        weighted_trust_score_pct=85.0,
        admissible=True,
    ))
    # 4. UNSAFE (trust = 60.0, error/fatal)
    empty_tracker.record_event(GovernanceEvent(
        timestamp=now,
        sector="IT",
        gating_reason="ELIGIBLE",
        integrity_state="UNSAFE",
        compatibility_codes=["COMPAT_GATING_CATEGORY_MISMATCH"],
        trust_score_pct=75.0,
        weighted_trust_score_pct=60.0,
        admissible=False,
    ))

    # Test Aggregations
    aggregates = empty_tracker.get_aggregates()
    assert aggregates["total_signals_processed"] == 4
    assert aggregates["gating_reason_distribution"] == {
        "ELIGIBLE": 2,
        "OBSERVER_NOT_ELIGIBLE": 1,
        "UNKNOWN": 1,
    }
    assert aggregates["integrity_state_distribution"] == {
        "VERIFIED": 2,
        "DEGRADED": 1,
        "UNSAFE": 1,
    }
    assert aggregates["sector_eligibility"] == {
        "TELECOM": {"eligible": 1, "gated": 1},  # index 1 (eligible), index 3 (gated because gating_reason=UNKNOWN)
        "IT": {"eligible": 0, "gated": 2},       # index 2 (gated because observer_not_eligible), index 4 (gated because inadmissible)
    }
    assert aggregates["trust_histogram_buckets"] == {
        "highly_trusted": 2,  # 100.0, 100.0
        "degraded": 1,        # 85.0
        "unsafe": 1,          # 60.0
    }

    # Test Timeline chronological sorting
    timeline = empty_tracker.get_timeline(limit=2)
    assert len(timeline) == 2
    # Ensure ordered chronologically (last two events)
    assert timeline[0]["gating_reason"] == "UNKNOWN"
    assert timeline[1]["gating_reason"] == "ELIGIBLE"

    # Test Drift Metrics
    drift = empty_tracker.get_drift_metrics()
    assert drift["normalization_drift_pct"] == 0.0
    assert drift["taxonomy_drift_pct"] == 0.0
    assert drift["semantic_drift_pct"] == 25.0         # 1 out of 4 (COMPAT_UNKNOWN_GATING_REASON)
    assert drift["interpretation_drift_pct"] == 25.0   # 1 out of 4 (COMPAT_GATING_CATEGORY_MISMATCH)

    # Test Admissibility and Health Summary
    health = empty_tracker.get_admissibility_and_health()
    assert health["admissible_count"] == 3
    assert health["blocked_count"] == 1
    assert health["avg_trust_score_pct"] == 93.0       # (100+100+97+75)/4 = 372/4 = 93.0
    assert health["avg_weighted_trust_score_pct"] == 86.25  # (100+100+85+60)/4 = 345/4 = 86.25
    assert health["system_health_state"] == "UNSAFE"   # since there is an UNSAFE event

    # Test Friction Telemetry
    friction = empty_tracker.get_friction_telemetry()
    assert friction["observer_blocks"] == 1            # OBSERVER_NOT_ELIGIBLE
    assert friction["regime_blocks"] == 0
    assert friction["unknown_blocks"] == 1             # UNKNOWN


def test_tracker_healthy_and_degraded_health_states(empty_tracker):
    # 1. Empty tracker is HEALTHY
    h0 = empty_tracker.get_admissibility_and_health()
    assert h0["system_health_state"] == "HEALTHY"

    # 2. Only VERIFIED events -> HEALTHY
    empty_tracker.record_event(GovernanceEvent(
        timestamp=100.0,
        sector="TELECOM",
        gating_reason="ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))
    h1 = empty_tracker.get_admissibility_and_health()
    assert h1["system_health_state"] == "HEALTHY"

    # 3. VERIFIED + DEGRADED -> DEGRADED
    empty_tracker.record_event(GovernanceEvent(
        timestamp=101.0,
        sector="TELECOM",
        gating_reason="UNKNOWN",
        integrity_state="DEGRADED",
        compatibility_codes=["COMPAT_UNKNOWN_GATING_REASON"],
        trust_score_pct=97.0,
        weighted_trust_score_pct=95.0,
        admissible=True,
    ))
    h2 = empty_tracker.get_admissibility_and_health()
    assert h2["system_health_state"] == "DEGRADED"


def test_tracker_to_dashboard_payload_contract(empty_tracker):
    empty_tracker.record_event(GovernanceEvent(
        timestamp=100.0,
        sector="TELECOM",
        gating_reason="ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))

    payload = empty_tracker.to_dashboard_payload()
    assert payload["schema_version"] == DASHBOARD_SCHEMA_VERSION
    assert "generated_at" in payload
    assert payload["system_health_state"] == "HEALTHY"
    assert payload["summary_metrics"]["total_signals_processed"] == 1
    assert "gating_reason_distribution" in payload
    assert "trust_histogram_buckets" in payload
    assert "drift_analysis" in payload
    assert "friction_telemetry" in payload
    assert len(payload["timeline"]) == 1


# --- API Endpoint Client Tests ---

test_app = FastAPI()
test_app.include_router(observability_router, prefix="/observability")
client = TestClient(test_app)

def test_api_get_governance_metrics():
    response = client.get("/observability/metrics/governance")
    assert response.status_code == 200
    data = response.json()
    assert data["schema_version"] == DASHBOARD_SCHEMA_VERSION
    assert "system_health_state" in data
    assert "summary_metrics" in data
    assert "drift_analysis" in data
    assert "friction_telemetry" in data
    assert "timeline" in data


def test_api_post_governance_record():
    payload = {
        "sector": "TELECOM",
        "compatible": True,
        "gating_reason": "ELIGIBLE",
        "issues": []
    }
    response = client.post("/observability/metrics/governance/record", json=payload)
    assert response.status_code == 200
    assert response.json()["status"] == "SUCCESS"

    # Verify that it was recorded by fetching metrics again
    get_res = client.get("/observability/metrics/governance")
    data = get_res.json()
    assert data["summary_metrics"]["total_signals_processed"] >= 6  # 5 pre-populated + 1 new
