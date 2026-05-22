from fastapi import APIRouter
from typing import Dict, Any, List
from pydantic import BaseModel, Field
import time

from backend.app.core.observability.governance import (
    GovernanceObservabilityTracker,
    GovernanceEvent,
)

router = APIRouter()

# Global Tracker Instance
governance_tracker = GovernanceObservabilityTracker()

# Pre-populate startup mock history
def _prepopulate_history():
    now = time.time()
    # 1. Healthy eligible telecom signal
    governance_tracker.record_event(GovernanceEvent(
        timestamp=now - 3600 * 5,
        sector="TELECOM",
        gating_reason="ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))
    # 2. Healthy gated IT signal due to observer
    governance_tracker.record_event(GovernanceEvent(
        timestamp=now - 3600 * 4,
        sector="IT",
        gating_reason="OBSERVER_NOT_ELIGIBLE",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))
    # 3. Degraded telecom signal with unknown gating reason (warning)
    governance_tracker.record_event(GovernanceEvent(
        timestamp=now - 3600 * 3,
        sector="TELECOM",
        gating_reason="UNKNOWN",
        integrity_state="DEGRADED",
        compatibility_codes=["COMPAT_UNKNOWN_GATING_REASON"],
        trust_score_pct=97.0,
        weighted_trust_score_pct=95.0,
        admissible=True,
    ))
    # 4. Healthy gated telecom signal due to closed window
    governance_tracker.record_event(GovernanceEvent(
        timestamp=now - 3600 * 2,
        sector="TELECOM",
        gating_reason="SESSION_CLOSED_TELECOM_WINDOW",
        integrity_state="VERIFIED",
        compatibility_codes=[],
        trust_score_pct=100.0,
        weighted_trust_score_pct=100.0,
        admissible=True,
    ))
    # 5. Unsafe IT signal with normalization version mismatch (error/fatal)
    governance_tracker.record_event(GovernanceEvent(
        timestamp=now - 3600 * 1,
        sector="IT",
        gating_reason="ELIGIBLE",
        integrity_state="UNSAFE",
        compatibility_codes=["COMPAT_NORMALIZATION_VERSION_MISMATCH"],
        trust_score_pct=75.0,
        weighted_trust_score_pct=70.0,
        admissible=False,
    ))

_prepopulate_history()


# Ingestion Schemas
class IngestIssueModel(BaseModel):
    code: str
    severity: str
    message: str


class IngestResultModel(BaseModel):
    sector: str
    compatible: bool
    gating_reason: str
    issues: List[IngestIssueModel] = Field(default_factory=list)
    policy_version: str = "v1"


@router.get("/metrics/system")
def get_system_metrics() -> Dict[str, Any]:
    return {"latency": {"avg_ingestion_ms": 12.5, "avg_decision_ms": 45.0}}


@router.get("/metrics/decisions")
def get_decision_metrics() -> Dict[str, Any]:
    return {
        "rolling_accuracy": 0.62,
        "hold_vs_buy_ratio": 4.5,
        "rejection_reasons": {"LATENCY": 10, "RISK": 40, "CONSENSUS": 50}
    }


@router.get("/metrics/signals")
def get_signal_metrics() -> Dict[str, Any]:
    return {"conversion_rate": 0.15}


@router.get("/metrics/live-validation")
def get_live_validation_metrics() -> Dict[str, Any]:
    return {
        "outcomes_1m": {"win": 45, "loss": 30, "neutral": 25},
        "outcomes_5m": {"win": 50, "loss": 40, "neutral": 10},
        "hit_rate_pct": 55.5
    }


@router.get("/metrics/execution-drift")
def get_execution_drift_metrics() -> Dict[str, Any]:
    return {
        "avg_drift_pct": 0.0015,
        "max_drift_pct": 0.003,
        "alerts_triggered": 2
    }


@router.get("/metrics/governance")
def get_governance_metrics() -> Dict[str, Any]:
    """
    Exposes unified dashboard metrics matching version governance.
    """
    return governance_tracker.to_dashboard_payload()


@router.post("/metrics/governance/record")
def record_governance_result(payload: IngestResultModel) -> Dict[str, Any]:
    """
    Inward/Testing/Simulation endpoint to record compatibility validation results.
    """
    from backend.app.core.replay.compatibility_validator import (
        ReplayCompatibilityIssue,
        CompatibilityCode,
        CompatibilitySeverity,
        ReplayCompatibilityResult,
    )

    issues = []
    for iss in payload.issues:
        issues.append(
            ReplayCompatibilityIssue(
                code=CompatibilityCode(iss.code),
                severity=CompatibilitySeverity(iss.severity),
                message=iss.message,
            )
        )

    result = ReplayCompatibilityResult(
        compatible=payload.compatible,
        issues=issues,
    )

    governance_tracker.record_result(
        sector=payload.sector,
        result=result,
        gating_reason=payload.gating_reason,
        policy_version=payload.policy_version,
    )
    return {"status": "SUCCESS", "message": "Governance event successfully recorded"}
