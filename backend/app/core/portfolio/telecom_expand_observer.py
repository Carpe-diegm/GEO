from typing import Any, Optional
from datetime import datetime, time as dtime
import pytz

IST = pytz.timezone("Asia/Kolkata")
_EXPAND_CUTOFF = dtime(14, 30)  # mirrors ExecutionGovernanceSettings.TELECOM_EXPAND_CUTOFF


def is_telecom_expand_window_open(now: Optional[datetime] = None) -> bool:
    """Return True only before 14:30 IST. Hard False after that."""
    if now is None:
        now = datetime.now(IST)
    elif now.tzinfo is None:
        now = IST.localize(now)
    else:
        now = now.astimezone(IST)
    return now.time() < _EXPAND_CUTOFF



class TelecomExpandObserver:
    """
    Phase 10A: Telecom Expansion (Observe-Only).
    Answers: if telecom had one extra capacity slot during contention, would it have added value?
    No live routing changes. Purely shadow telemetry.
    """

    def evaluate_shadow_expand(
        self,
        sector: str,
        was_deferred: bool,
        deferred_shadow_slippage_bps: Optional[float],
        portfolio_realized_slippage_bps: Optional[float],
        hypothetical_slot_available: bool = True,
    ) -> dict:
        """
        Evaluate whether a deferred telecom intent would have been economically
        beneficial with one extra capacity slot.

        Only fires when:
        - sector == "TELECOM"
        - intent was deferred by capacity
        - a hypothetical extra slot would have been available
        """
        # Only evaluate for deferred TELECOM intents
        if sector != "TELECOM" or not was_deferred or not hypothetical_slot_available:
            return {
                "telecom_shadow_expand": False,
                "telecom_shadow_expand_alpha_bps": None,
                "telecom_shadow_expand_reason": "NOT_APPLICABLE",
            }

        # Insufficient data to evaluate
        if deferred_shadow_slippage_bps is None or portfolio_realized_slippage_bps is None:
            return {
                "telecom_shadow_expand": False,
                "telecom_shadow_expand_alpha_bps": None,
                "telecom_shadow_expand_reason": "INSUFFICIENT_DATA",
            }

        # Positive expansion signal: deferred trade would have been cleaner than portfolio avg
        alpha_bps = portfolio_realized_slippage_bps - deferred_shadow_slippage_bps

        if deferred_shadow_slippage_bps <= portfolio_realized_slippage_bps:
            return {
                "telecom_shadow_expand": True,
                "telecom_shadow_expand_alpha_bps": round(alpha_bps, 4),
                "telecom_shadow_expand_reason": "DEFERRED_SHADOW_CLEANER_THAN_PORTFOLIO",
            }
        else:
            return {
                "telecom_shadow_expand": False,
                "telecom_shadow_expand_alpha_bps": round(alpha_bps, 4),
                "telecom_shadow_expand_reason": "DEFERRED_SHADOW_WORSE_THAN_PORTFOLIO",
            }
