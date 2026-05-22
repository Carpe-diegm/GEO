from dataclasses import dataclass, field
from datetime import datetime, timezone
from collections import deque
from typing import Any, Dict, List, Optional
import time

from backend.app.core.replay.compatibility_validator import (
    ReplayCompatibilityResult,
    ReplayCompatibilityIssue,
    CompatibilityCode,
)


DASHBOARD_SCHEMA_VERSION = "governance_dashboard_v1"


@dataclass(frozen=True)
class GovernanceEvent:
    """
    Immutable representation of a single semantic execution validation event.
    """
    timestamp: float  # POSIX timestamp
    sector: str
    gating_reason: str
    integrity_state: str  # VERIFIED, DEGRADED, UNSAFE
    compatibility_codes: List[str]  # e.g., ["COMPAT_DEPRECATED_GATING_REASON"]
    trust_score_pct: float
    weighted_trust_score_pct: float
    admissible: bool  # compatible
    policy_version: str = "v1"


class GovernanceObservabilityTracker:
    """
    Strictly observational aggregator of governance-grade execution telemetry.
    Collects raw GovernanceEvents and exposes derived dashboard metrics.
    """

    def __init__(self, max_history: int = 1000):
        self.events: deque[GovernanceEvent] = deque(maxlen=max_history)

    def record_event(self, event: GovernanceEvent) -> None:
        """
        Record a raw immutable governance event.
        """
        self.events.append(event)

    def record_result(
        self,
        sector: str,
        result: ReplayCompatibilityResult,
        gating_reason: str,
        policy_version: str = "v1",
        timestamp: Optional[float] = None,
    ) -> None:
        """
        Ingest compatibility result directly and convert it into a GovernanceEvent.
        """
        if timestamp is None:
            timestamp = time.time()

        profile = result.trust_profile
        codes = [issue.code.value for issue in result.issues]

        event = GovernanceEvent(
            timestamp=timestamp,
            sector=sector,
            gating_reason=gating_reason,
            integrity_state=profile.semantic_integrity_state,
            compatibility_codes=codes,
            trust_score_pct=profile.trust_score_pct,
            weighted_trust_score_pct=profile.weighted_trust_score_pct,
            admissible=result.compatible,
            policy_version=policy_version,
        )
        self.record_event(event)

    def get_aggregates(self) -> Dict[str, Any]:
        """
        AGGREGATION DOMAIN
        Returns counters, sector eligibility ratios, and trust score histograms.
        """
        total = len(self.events)
        gating_dist: Dict[str, int] = {}
        integrity_dist: Dict[str, int] = {"VERIFIED": 0, "DEGRADED": 0, "UNSAFE": 0}
        sector_stats: Dict[str, Dict[str, int]] = {}

        # Histogram buckets
        histogram = {
            "highly_trusted": 0,  # 90.0 - 100.0
            "degraded": 0,        # 70.0 - 89.99
            "unsafe": 0,          # < 70.0
        }

        for ev in self.events:
            # Gating reason counts
            gating_dist[ev.gating_reason] = gating_dist.get(ev.gating_reason, 0) + 1

            # Integrity state counts
            if ev.integrity_state in integrity_dist:
                integrity_dist[ev.integrity_state] += 1

            # Sector stats
            if ev.sector not in sector_stats:
                sector_stats[ev.sector] = {"eligible": 0, "gated": 0}
            if ev.admissible and ev.gating_reason == "ELIGIBLE":
                sector_stats[ev.sector]["eligible"] += 1
            else:
                sector_stats[ev.sector]["gated"] += 1

            # Histogram categorization
            score = ev.weighted_trust_score_pct
            if score >= 90.0:
                histogram["highly_trusted"] += 1
            elif score >= 70.0:
                histogram["degraded"] += 1
            else:
                histogram["unsafe"] += 1

        return {
            "total_signals_processed": total,
            "gating_reason_distribution": gating_dist,
            "integrity_state_distribution": integrity_dist,
            "sector_eligibility": sector_stats,
            "trust_histogram_buckets": histogram,
        }

    def get_timeline(self, limit: int = 50) -> List[Dict[str, Any]]:
        """
        TIMELINE DOMAIN
        Returns ordered chronological history of compatibility events.
        """
        sorted_events = sorted(self.events, key=lambda x: x.timestamp)
        timeline = []
        for ev in sorted_events[-limit:]:
            timeline.append({
                "timestamp": datetime.fromtimestamp(ev.timestamp, tz=timezone.utc).isoformat(),
                "sector": ev.sector,
                "gating_reason": ev.gating_reason,
                "integrity_state": ev.integrity_state,
                "compatibility_codes": ev.compatibility_codes,
                "trust_score_pct": ev.trust_score_pct,
                "weighted_trust_score_pct": ev.weighted_trust_score_pct,
                "admissible": ev.admissible,
                "policy_version": ev.policy_version,
            })
        return timeline

    def get_drift_metrics(self) -> Dict[str, Any]:
        """
        DRIFT DOMAIN
        Calculates separate semantic degradation and version mismatch rates.
        """
        total = len(self.events)
        if total == 0:
            return {
                "normalization_drift_pct": 0.0,
                "taxonomy_drift_pct": 0.0,
                "semantic_drift_pct": 0.0,
                "interpretation_drift_pct": 0.0,
            }

        norm_mismatches = 0
        tax_mismatches = 0
        semantic_issues = 0
        interpretation_issues = 0

        for ev in self.events:
            for code in ev.compatibility_codes:
                if code == CompatibilityCode.NORMALIZATION_VERSION_MISMATCH.value:
                    norm_mismatches += 1
                elif code == CompatibilityCode.GATING_TAXONOMY_VERSION_MISMATCH.value:
                    tax_mismatches += 1
                elif code in {
                    CompatibilityCode.UNKNOWN_GATING_REASON.value,
                    CompatibilityCode.UNCLASSIFIED_GATING_REASON.value,
                }:
                    semantic_issues += 1
                elif code == CompatibilityCode.GATING_CATEGORY_MISMATCH.value:
                    interpretation_issues += 1

        return {
            "normalization_drift_pct": round((norm_mismatches / total) * 100, 2),
            "taxonomy_drift_pct": round((tax_mismatches / total) * 100, 2),
            "semantic_drift_pct": round((semantic_issues / total) * 100, 2),
            "interpretation_drift_pct": round((interpretation_issues / total) * 100, 2),
        }

    def get_admissibility_and_health(self) -> Dict[str, Any]:
        """
        ADMISSIBILITY DOMAIN & HEALTH SUMMARY
        Computes rolling statistics and global system health states.
        """
        total = len(self.events)
        if total == 0:
            return {
                "admissible_count": 0,
                "blocked_count": 0,
                "avg_trust_score_pct": 100.0,
                "avg_weighted_trust_score_pct": 100.0,
                "system_health_state": "HEALTHY",
            }

        admissible = sum(1 for ev in self.events if ev.admissible)
        blocked = total - admissible
        sum_flat = sum(ev.trust_score_pct for ev in self.events)
        sum_weighted = sum(ev.weighted_trust_score_pct for ev in self.events)

        # Derived System Health
        # UNSAFE: Replay trust is compromised by any UNSAFE events.
        # DEGRADED: No unsafe events, but some warning or degraded states are elevated.
        # HEALTHY: Everything is verified and clean.
        has_unsafe = any(ev.integrity_state == "UNSAFE" for ev in self.events)
        has_degraded = any(ev.integrity_state == "DEGRADED" for ev in self.events)

        if has_unsafe:
            system_health_state = "UNSAFE"
        elif has_degraded:
            system_health_state = "DEGRADED"
        else:
            system_health_state = "HEALTHY"

        return {
            "admissible_count": admissible,
            "blocked_count": blocked,
            "avg_trust_score_pct": round(sum_flat / total, 2),
            "avg_weighted_trust_score_pct": round(sum_weighted / total, 2),
            "system_health_state": system_health_state,
        }

    def get_friction_telemetry(self) -> Dict[str, Any]:
        """
        FRICTION TELEMETRY DOMAIN
        Categorizes blocks by specific policy constraints.
        """
        friction = {
            "regime_blocks": 0,
            "session_closed_blocks": 0,
            "observer_blocks": 0,
            "internal_errors": 0,
            "unknown_blocks": 0,
        }

        for ev in self.events:
            if ev.gating_reason == "ELIGIBLE":
                continue
            reason = ev.gating_reason
            if reason.startswith("REGIME_BLOCKED"):
                friction["regime_blocks"] += 1
            elif reason.startswith("SESSION_CLOSED"):
                friction["session_closed_blocks"] += 1
            elif reason == "OBSERVER_NOT_ELIGIBLE":
                friction["observer_blocks"] += 1
            elif reason == "INTERNAL_ERROR":
                friction["internal_errors"] += 1
            else:
                friction["unknown_blocks"] += 1

        return friction

    def to_dashboard_payload(self) -> Dict[str, Any]:
        """
        Exposes unified dashboard metrics matching version governance.
        """
        aggregates = self.get_aggregates()
        admissibility = self.get_admissibility_and_health()
        drift = self.get_drift_metrics()
        timeline = self.get_timeline()
        friction = self.get_friction_telemetry()

        return {
            "schema_version": DASHBOARD_SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "system_health_state": admissibility["system_health_state"],
            "summary_metrics": {
                "total_signals_processed": aggregates["total_signals_processed"],
                "admissible_count": admissibility["admissible_count"],
                "blocked_count": admissibility["blocked_count"],
                "avg_trust_score_pct": admissibility["avg_trust_score_pct"],
                "avg_weighted_trust_score_pct": admissibility["avg_weighted_trust_score_pct"],
            },
            "gating_reason_distribution": aggregates["gating_reason_distribution"],
            "integrity_state_distribution": aggregates["integrity_state_distribution"],
            "trust_histogram_buckets": aggregates["trust_histogram_buckets"],
            "sector_eligibility": aggregates["sector_eligibility"],
            "drift_analysis": drift,
            "friction_telemetry": friction,
            "timeline": timeline,
        }
