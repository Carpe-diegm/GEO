from typing import Optional

class ITExpandObserver:
    """
    Phase 13A: IT Sector Adaptivity (Observe-Only).
    Evaluates deferred IT intents to measure potential expansion alpha.
    """
    BASELINE_SLIPPAGE_BPS = 12.1

    def evaluate(self, deferred_slippage_bps: Optional[float]):
        """
        Compute shadow alpha against the portfolio-wide baseline.
        """
        if deferred_slippage_bps is None:
            return {
                "it_shadow_expand": False,
                "it_shadow_alpha_bps": None,
            }

        # Alpha = Baseline (what we could have gotten) - Deferred (what we missed)
        alpha = self.BASELINE_SLIPPAGE_BPS - deferred_slippage_bps

        return {
            "it_shadow_expand": alpha > 0,
            "it_shadow_alpha_bps": float(round(alpha, 4)),
        }
