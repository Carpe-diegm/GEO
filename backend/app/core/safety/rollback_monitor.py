from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional
import logging

logger = logging.getLogger(__name__)

@dataclass
class LiveExecutionObservation:
    intent_id: str
    symbol: str
    paper_fill_price: float
    live_fill_price: float
    paper_slippage_bps: float
    live_slippage_bps: float
    broker_latency_ms: int
    timestamp: datetime = datetime.now(timezone.utc)

@dataclass
class RollbackDecision:
    triggered: bool
    action: Literal["NONE", "SYMBOL_FREEZE", "GLOBAL_PAPER_FALLBACK"]
    reason_codes: List[str]

class RollbackMonitor:
    """
    Authority for live execution safety.
    
    Rules:
      - GLOBAL fallback if slippage > 2x paper for 3 consecutive live fills.
      - GLOBAL fallback if latency > 500ms for 2 consecutive fills.
      - GLOBAL fallback on any ghost trade detection.
    """

    MAX_SLIPPAGE_MULTIPLIER = 2.0
    SLIPPAGE_BREACH_LIMIT    = 3
    
    # Tier 3 Harder Constraints
    MAX_LATENCY_MS           = 300   # Tightened from 500ms
    LATENCY_BREACH_LIMIT     = 2
    MAX_REALITY_GAP          = 0.0003 # 0.03%
    REALITY_GAP_BREACH_LIMIT = 3
    
    # Soft Throttle (Tier 3 Symbol-Local)
    SOFT_SLIPPAGE_RATIO_LIMIT = 1.60
    SOFT_SPREAD_EXP_LIMIT     = 0.00055 # 5.5 bps
    SOFT_BREACH_LIMIT         = 2

    def __init__(self):
        # symbol -> consecutive_slippage_breaches
        self.slippage_counters: Dict[str, int] = {}
        # symbol -> consecutive_reality_gap_breaches
        self.reality_gap_counters: Dict[str, int] = {}
        # global consecutive_latency_breaches
        self.latency_counter: int = 0
        self.is_global_fallback: bool = False
        # symbol -> is_throttled
        self.symbol_throttles: Dict[str, bool] = {}

    def compute_live_reality_gap(self, obs: LiveExecutionObservation) -> float:
        if obs.paper_fill_price == 0:
            return 0.0
        return abs(obs.paper_fill_price - obs.live_fill_price) / obs.paper_fill_price

    def record_fill(self, obs: LiveExecutionObservation, spread_exp_bps: float) -> RollbackDecision:
        """
        Processes a live fill observation and returns the safety decision.
        """
        if self.is_global_fallback:
            return RollbackDecision(True, "GLOBAL_PAPER_FALLBACK", ["ALREADY_IN_FALLBACK"])

        reasons = []
        action = "NONE"

        # 1. Reality Gap Check (Global Hard Rollback)
        gap = self.compute_live_reality_gap(obs)
        if gap > self.MAX_REALITY_GAP:
            self.reality_gap_counters[obs.symbol] = self.reality_gap_counters.get(obs.symbol, 0) + 1
        else:
            self.reality_gap_counters[obs.symbol] = 0
            
        if self.reality_gap_counters.get(obs.symbol, 0) >= self.REALITY_GAP_BREACH_LIMIT:
            action = "GLOBAL_PAPER_FALLBACK"
            reasons.append("CONSECUTIVE_REALITY_GAP_BREACH")

        # 2. Slippage Check (2x multiplier - Global Hard Rollback)
        if obs.live_slippage_bps > (obs.paper_slippage_bps * self.MAX_SLIPPAGE_MULTIPLIER):
            self.slippage_counters[obs.symbol] = self.slippage_counters.get(obs.symbol, 0) + 1
        else:
            self.slippage_counters[obs.symbol] = 0

        if self.slippage_counters.get(obs.symbol, 0) >= self.SLIPPAGE_BREACH_LIMIT:
            action = "GLOBAL_PAPER_FALLBACK"
            reasons.append("CONSECUTIVE_SLIPPAGE_BREACH")

        # 3. Latency Check (Global Hard Rollback)
        if obs.broker_latency_ms > self.MAX_LATENCY_MS:
            self.latency_counter += 1
        else:
            self.latency_counter = 0

        if self.latency_counter >= self.LATENCY_BREACH_LIMIT:
            action = "GLOBAL_PAPER_FALLBACK"
            reasons.append("CONSECUTIVE_LATENCY_BREACH")

        # 4. Soft Throttle Check (Symbol-Local 50% Reduction)
        # Ratio check
        ratio = (obs.live_slippage_bps / obs.paper_slippage_bps) if obs.paper_slippage_bps > 0 else 1.0
        if ratio > self.SOFT_SLIPPAGE_RATIO_LIMIT or spread_exp_bps > self.SOFT_SPREAD_EXP_LIMIT:
            # We don't maintain a counter for soft breaches yet, 
            # let's just trigger SYMBOL_FREEZE if action is still NONE
            if action == "NONE":
                action = "SYMBOL_FREEZE" # Simplified for this tier
                reasons.append("SOFT_THROTTLE_BREACH")

        # 5. Final decision
        if action == "GLOBAL_PAPER_FALLBACK":
            self.is_global_fallback = True
            return RollbackDecision(True, action, reasons)

        return RollbackDecision(action != "NONE", action, reasons)

    def trigger_ghost_trade_fallback(self) -> RollbackDecision:
        """Immediate global fallback on ghost trade detection."""
        self.is_global_fallback = True
        return RollbackDecision(True, "GLOBAL_PAPER_FALLBACK", ["GHOST_TRADE_DETECTED"])
