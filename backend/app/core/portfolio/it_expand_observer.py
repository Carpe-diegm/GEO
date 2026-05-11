class ITExpandObserver:
    """
    Stateless helper for Phase 13A (IT Expansion Observe-Only).
    Evaluates missed opportunity (alpha) for deferred IT intents.
    """
    def evaluate(
        self,
        *,
        sector: str,
        was_deferred: bool,
        deferred_reason: str | None,
        deferred_slippage_bps: float | None,
        portfolio_avg_slippage_bps: float,
        regime_state_smoothed: str,
    ) -> dict:
        # 1. Eligibility Check
        if sector != "IT":
            return {"it_shadow_expand": None, "it_shadow_alpha_bps": None}

        if regime_state_smoothed == "STRESSED":
            return {"it_shadow_expand": None, "it_shadow_alpha_bps": None}

        if not was_deferred:
            return {"it_shadow_expand": None, "it_shadow_alpha_bps": None}

        if deferred_slippage_bps is None:
            return {"it_shadow_expand": None, "it_shadow_alpha_bps": None}

        # 2. Alpha Calculation
        # Positive alpha means the deferred trade would have performed better (lower slippage) 
        # than the portfolio average.
        alpha = portfolio_avg_slippage_bps - deferred_slippage_bps

        return {
            "it_shadow_expand": alpha > 0,
            "it_shadow_alpha_bps": alpha,
        }
