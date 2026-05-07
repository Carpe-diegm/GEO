from typing import Dict, Literal

class ExecutionState:
    """
    Manages system mode, rollout tiers, and risk multipliers.
    """
    
    TIER_MULTIPLIERS = {
        "TIER_1": 0.1,
        "TIER_2": 0.4,
        "TIER_3": 1.0,
    }

    def __init__(self, config: Dict):
        self.mode = config.get("SYSTEM_MODE", "PAPER_TRADING")
        self.rollout_tier: Literal["TIER_1", "TIER_2", "TIER_3"] = config.get("ROLLOUT_TIER", "TIER_1")
        self.available_capital = config.get("AVAILABLE_CAPITAL", 0.0)
        self.tier_capital_pct = {
            "TIER_1": 0.05,
            "TIER_2": 0.20,
            "TIER_3": 1.00,
        }
        self.trading_enabled = True

    def get_live_risk_multiplier(self) -> float:
        return self.TIER_MULTIPLIERS.get(self.rollout_tier, 0.0)

    def get_tier_capital_limit(self) -> float:
        return self.available_capital * self.tier_capital_pct.get(self.rollout_tier, 0.0)

    def calculate_final_multiplier(self, symbol: str) -> float:
        """
        Calculates the final multiplier by applying institutional layers:
          1. Tier Cap
          2. Symbol Governor (Hard Cap)
          3. Adaptive Controller (Dynamic Sizing)
        """
        # Tier Cap (Global)
        tier_cap = self.TIERS[self.current_tier]["multiplier"]
        
        # Symbol-specific hard cap
        symbol_hard_cap = self.SYMBOL_CAPS.get(symbol, 1.0)
        
        # Adaptive Recommendation (Phase 6.2B Active)
        # In production, this pulls from the live controller state
        adaptive_rec = self.adaptive_controller.get_multiplier(symbol)
        
        # Final sizing: The most restrictive layer always wins
        final_multiplier = min(tier_cap, symbol_hard_cap, adaptive_rec)
        
        logger.info(f"SIZING: {symbol} | Cap: {symbol_hard_cap} | Adaptive: {adaptive_rec} | Final: {final_multiplier}")
        return final_multiplier

    def calculate_final_size(self, normal_risk_qty: int, price: float) -> int:
        """
        Final size = min(normal_risk_size * multiplier, available_tier_capital / price)
        """
        multiplier = self.get_live_risk_multiplier()
        limit_capital = self.get_tier_capital_limit()
        
        # 1. Scaled by risk multiplier
        scaled_qty = int(normal_risk_qty * multiplier)
        
        # 2. Capped by tier capital allocation
        cap_qty = int(limit_capital / price) if price > 0 else 0
        
        return max(0, min(scaled_qty, cap_qty))

    def check_concurrency_limit(self, current_open_positions: int) -> bool:
        """
        Tier 1 Rule: Max 1 concurrent live position for cleaner diagnostics.
        """
        if self.rollout_tier == "TIER_1" and current_open_positions >= 1:
            return False
        return True

    def is_paper_mode(self):
        return self.mode == "PAPER_TRADING"

    def block_execution(self):
        self.trading_enabled = False

    def allow_execution(self):
        self.trading_enabled = True
