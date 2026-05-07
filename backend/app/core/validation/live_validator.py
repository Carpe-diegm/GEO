class LiveValidator:
    """
    Evaluates execution realism against 4-tier drift escalation.
    Source of truth: simulated_fill_price (not decision_price).
    """

    DRIFT_TIER_1 = 0.0015   # < 0.15 %  → normal
    DRIFT_TIER_2 = 0.0030   # 0.15–0.30 % → confidence penalty
    DRIFT_TIER_3 = 0.0050   # 0.30–0.50 % → reduce size

    def evaluate_drift(self, expected_price: float, simulated_fill: float) -> dict:
        if expected_price == 0:
            return {"tier": "NORMAL", "action": "NONE", "drift": 0.0}

        drift = abs(expected_price - simulated_fill) / expected_price

        if drift < self.DRIFT_TIER_1:
            return {
                "tier": "NORMAL",
                "action": "NONE",
                "drift": drift,
            }

        if drift < self.DRIFT_TIER_2:
            return {
                "tier": "CONFIDENCE_PENALTY",
                "action": "REDUCE_CONFIDENCE",
                "drift": drift,
                "confidence_penalty": 0.20,
            }

        if drift < self.DRIFT_TIER_3:
            return {
                "tier": "REDUCE_SIZE",
                "action": "THROTTLE_POSITION",
                "drift": drift,
                "size_multiplier": 0.50,
            }

        return {
            "tier": "HARD_FREEZE",
            "action": "FREEZE_SYMBOL",
            "drift": drift,
        }

    def validate_execution(self, decision, fill) -> dict:
        """Convenience wrapper used by PaperOrchestrator."""
        decision_price = getattr(decision, "price", None) or (
            decision.get("price", 0.0) if isinstance(decision, dict) else 0.0
        )
        fill_price = getattr(fill, "fill_price", None) or (
            fill.get("fill_price", 0.0) if isinstance(fill, dict) else 0.0
        )
        result = self.evaluate_drift(decision_price, fill_price)
        result["valid"] = result["tier"] != "HARD_FREEZE"
        if result["tier"] == "HARD_FREEZE":
            result["reason"] = "SYMBOL_BLOCKED"
        return result
