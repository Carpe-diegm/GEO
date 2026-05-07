from enum import Enum
from typing import List
from dataclasses import dataclass, field


class PromotionStatus(str, Enum):
    PENDING_SAMPLE        = "PENDING_SAMPLE"        # not enough data yet
    REJECTED_MANUAL_REVIEW = "REJECTED_MANUAL_REVIEW" # data present but thresholds failed
    ELIGIBLE              = "ELIGIBLE"              # all windows pass, ready for live


@dataclass
class WindowResult:
    reality_gap: float
    avg_slippage_bps: float
    trade_count: int
    session_count: int
    eligible: bool
    reasons: List[str] = field(default_factory=list)


class PromotionGate:
    """
    Hard gate before live deployment.

    States:
      PENDING_SAMPLE        — minimum trade/session count not yet reached.
      REJECTED_MANUAL_REVIEW — sample count met but thresholds failed;
                               requires explicit human approval before retry.
      ELIGIBLE              — all three rolling windows pass simultaneously.

    Policy:
      - ALL three windows must pass simultaneously.
      - Minimum sample gate evaluated FIRST — prevents early false positives.
      - On REJECTED_MANUAL_REVIEW: no auto-reset; operator must clear manually.
      - Promotion gate reads only metrics output, never raw paper_trades.
    """

    MAX_REALITY_GAP_PCT = 0.15   # 15 %
    MAX_SLIPPAGE_BPS    = 20.0   # 20 bps
    MIN_TRADES          = 50
    MIN_SESSIONS        = 5

    # ── internal helpers ────────────────────────────────────────────────────

    def _sample_sufficient(self, trade_count: int, session_count: int) -> tuple[bool, List[str]]:
        reasons = []
        if trade_count < self.MIN_TRADES:
            reasons.append("INSUFFICIENT_TRADE_COUNT")
        if session_count < self.MIN_SESSIONS:
            reasons.append("INSUFFICIENT_SESSION_COUNT")
        return len(reasons) == 0, reasons

    def _evaluate_window(
        self,
        reality_gap: float,
        avg_slippage_bps: float,
        trade_count: int,
        session_count: int,
        unresolved_blocking_anomalies: int,
        zombie_orders: int,
        stale_data_violations: int,
        drift_alerts: int,
    ) -> WindowResult:
        reasons = []

        # sample gate first
        _, sample_reasons = self._sample_sufficient(trade_count, session_count)
        reasons.extend(sample_reasons)

        # metric gates — only checked if sample is sufficient
        if not sample_reasons:
            if reality_gap > self.MAX_REALITY_GAP_PCT:
                reasons.append("REALITY_GAP_EXCEEDED")
            if avg_slippage_bps > self.MAX_SLIPPAGE_BPS:
                reasons.append("SLIPPAGE_TOO_HIGH")

        # operational gates always apply
        if unresolved_blocking_anomalies > 0:
            reasons.append("UNRESOLVED_BLOCKING_ANOMALIES")
        if zombie_orders > 0:
            reasons.append("ZOMBIE_ORDERS_PRESENT")
        if stale_data_violations > 0:
            reasons.append("STALE_DATA_VIOLATIONS")
        if drift_alerts > 0:
            reasons.append("DRIFT_ALERT_ACTIVE")

        return WindowResult(
            reality_gap=reality_gap,
            avg_slippage_bps=avg_slippage_bps,
            trade_count=trade_count,
            session_count=session_count,
            eligible=len(reasons) == 0,
            reasons=reasons,
        )

    # ── public API ──────────────────────────────────────────────────────────

    def evaluate(
        self,
        last_50: dict,
        last_1_day: dict,
        last_5_sessions: dict,
        unresolved_blocking_anomalies: int = 0,
        zombie_orders: int = 0,
        stale_data_violations: int = 0,
        drift_alerts: int = 0,
    ) -> dict:
        """
        Returns structured promotion decision with explicit status.
        """
        window_inputs = {
            "last_50_trades":    last_50,
            "last_1_day":        last_1_day,
            "last_5_sessions":   last_5_sessions,
        }

        results = {
            label: self._evaluate_window(
                reality_gap=w.get("reality_gap", 1.0),
                avg_slippage_bps=w.get("avg_slippage_bps", 999.0),
                trade_count=w.get("trade_count", 0),
                session_count=w.get("session_count", 0),
                unresolved_blocking_anomalies=unresolved_blocking_anomalies,
                zombie_orders=zombie_orders,
                stale_data_violations=stale_data_violations,
                drift_alerts=drift_alerts,
            )
            for label, w in window_inputs.items()
        }

        all_eligible   = all(r.eligible for r in results.values())
        all_reasons    = []
        sample_reasons = []
        for r in results.values():
            for reason in r.reasons:
                if reason not in all_reasons:
                    all_reasons.append(reason)
                if "INSUFFICIENT" in reason and reason not in sample_reasons:
                    sample_reasons.append(reason)

        # determine explicit promotion status
        if sample_reasons:
            status = PromotionStatus.PENDING_SAMPLE
        elif all_eligible:
            status = PromotionStatus.ELIGIBLE
        else:
            status = PromotionStatus.REJECTED_MANUAL_REVIEW

        return {
            "promotion_status":     status.value,
            "eligible_for_live":    status == PromotionStatus.ELIGIBLE,
            "requires_manual_approval": status == PromotionStatus.REJECTED_MANUAL_REVIEW,
            "minimum_sample_check": {
                "min_trades_required":            self.MIN_TRADES,
                "min_sessions_required":          self.MIN_SESSIONS,
                "last_50_trade_count":            results["last_50_trades"].trade_count,
                "last_1_day_trade_count":         results["last_1_day"].trade_count,
                "last_5_sessions_trade_count":    results["last_5_sessions"].trade_count,
                "last_5_sessions_session_count":  results["last_5_sessions"].session_count,
            },
            "windows": {
                label: {
                    "eligible":         r.eligible,
                    "reality_gap":      r.reality_gap,
                    "avg_slippage_bps": r.avg_slippage_bps,
                    "reasons":          r.reasons,
                }
                for label, r in results.items()
            },
            "reasons": all_reasons,
        }
