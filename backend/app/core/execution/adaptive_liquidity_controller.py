import numpy as np
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional
import logging

logger = logging.getLogger(__name__)

@dataclass
class AdaptiveRecommendation:
    symbol: str
    recommended_multiplier: float
    active_regime: Literal["GREEN", "YELLOW", "RED"]
    candidate_regime: Literal["GREEN", "YELLOW", "RED"]
    signal_strength: Literal["LOW", "MEDIUM", "HIGH"]
    reason: str

class AdaptiveLiquidityController:
    """
    Optimizes position sizing by detecting execution curvature.
    
    Principles:
      - Notional-weighted slippage analysis.
      - Hysteresis: Regime change requires 2 consecutive confirming signals.
      - Adaptive sizing within institutional caps.
    """

    EXPANSION_STEP = 0.05
    REDUCTION_STEP  = 0.10
    
    def __init__(self, symbol_caps: Dict[str, float]):
        self.symbol_caps = symbol_caps
        # symbol -> current_active_regime
        self.active_regimes: Dict[str, str] = {s: "YELLOW" for s in symbol_caps}
        # symbol -> previous_candidate
        self.candidate_regimes: Dict[str, str] = {s: "YELLOW" for s in symbol_caps}
        # symbol -> current_multiplier
        self.multipliers: Dict[str, float] = {s: 0.4 for s in symbol_caps} # Initialized to Tier 2 level

    def process_fill_history(self, symbol: str, fills: List[dict]) -> AdaptiveRecommendation:
        """
        Analyzes the last 20 fills to produce a sizing recommendation.
        Fills should be a list of dicts with: slippage_bps, executed_notional, spread_exp_bps.
        """
        if not fills:
            return self._default_rec(symbol, "NO_DATA")

        # 1. Compute Notional-Weighted Metrics
        notionals = np.array([f.get("executed_notional", 1.0) for f in fills])
        slippages = np.array([f.get("slippage_bps", 0.0) for f in fills])
        spread_exps = np.array([f.get("spread_exp_bps", 0.0) for f in fills])
        
        total_notional = np.sum(notionals)
        weighted_slippage = np.sum(slippages * notionals) / total_notional if total_notional > 0 else 0
        
        # 2. Detect Convexity / Trend
        # Slippage acceleration: Last 5 vs Previous 15
        if len(fills) >= 10:
            recent_avg = np.mean(slippages[-5:])
            prior_avg = np.mean(slippages[:-5])
            acceleration = (recent_avg / prior_avg) - 1 if prior_avg > 0 else 0
        else:
            acceleration = 0

        # 3. Determine Candidate Regime
        new_candidate = "YELLOW"
        reason = "STABLE_EXECUTION"
        
        if acceleration > 0.08 or any(f.get("spread_exp_bps", 0) > 5.5 for f in fills[-2:]):
            new_candidate = "RED"
            reason = "CONVEX_SLIPPAGE_DETECTED"
        elif acceleration < -0.05 and weighted_slippage < 15.0:
            new_candidate = "GREEN"
            reason = "LIQUIDITY_SURPLUS"

        # 4. Apply Hysteresis
        if new_candidate == self.candidate_regimes[symbol]:
            # Confirmed regime change
            self.active_regimes[symbol] = new_candidate
        
        self.candidate_regimes[symbol] = new_candidate
        
        # 5. Update Multiplier (only if B-phase active, otherwise just log)
        current = self.multipliers[symbol]
        if self.active_regimes[symbol] == "RED":
            new_mult = max(0.1, current - self.REDUCTION_STEP)
        elif self.active_regimes[symbol] == "GREEN":
            new_mult = min(self.symbol_caps.get(symbol, 1.0), current + self.EXPANSION_STEP)
        else:
            new_mult = current
            
        self.multipliers[symbol] = round(new_mult, 2)

        # 6. Signal Strength (Sample density based)
        strength = "LOW"
        if len(fills) >= 20:
            strength = "HIGH"
        elif len(fills) >= 10:
            strength = "MEDIUM"

        return AdaptiveRecommendation(
            symbol=symbol,
            recommended_multiplier=self.multipliers[symbol],
            active_regime=self.active_regimes[symbol],
            candidate_regime=new_candidate,
            signal_strength=strength,
            reason=reason
        )

    def _default_rec(self, symbol, reason):
        return AdaptiveRecommendation(
            symbol=symbol,
            recommended_multiplier=self.multipliers.get(symbol, 0.4),
            active_regime=self.active_regimes.get(symbol, "YELLOW"),
            candidate_regime=self.candidate_regimes.get(symbol, "YELLOW"),
            signal_strength="LOW",
            reason=reason
        )
