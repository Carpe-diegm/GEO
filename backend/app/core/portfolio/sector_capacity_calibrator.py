from typing import Dict, Any, Optional
from collections import defaultdict, deque

class SectorCapacityCalibrator:
    """
    Phase 9A: Adaptive Sector Capacity Calibration (Observe-Only).
    Evaluates current sector congestion, deferred opportunity alpha, and capacity utilization
    to recommend a capacity state (EXPAND, HOLD, CONTRACT) and a hypothetical shadow cap.
    """
    
    def __init__(self):
        self._history = defaultdict(lambda: deque(maxlen=20))
        self._banking_contract_streak = 0
        self._banking_hold_streak = 0
        self._effective_banking_live_cap = 3

    def _update_banking_live_cap(self, smoothed_state: str) -> int:
        if smoothed_state == "CONTRACT":
            self._banking_contract_streak += 1
            self._banking_hold_streak = 0
            if self._banking_contract_streak >= 2:
                self._effective_banking_live_cap = 2
        elif smoothed_state == "HOLD":
            self._banking_hold_streak += 1
            self._banking_contract_streak = 0
            if self._banking_hold_streak >= 2:
                self._effective_banking_live_cap = 3
        # Ignore EXPAND completely
        return self._effective_banking_live_cap

    def _congestion_cost(
        self,
        overlap_delta_bps: float,
        queue_wait_ms: float,
        cap_hit: bool,
        reasons: list
    ) -> float:
        cost = 0.0
        
        # A. Overlap slippage penalty
        if overlap_delta_bps > 2.0:
            cost -= 24
            reasons.append("HIGH_OVERLAP_CURVATURE")
        elif overlap_delta_bps >= 1.4:
            cost -= 16
        elif overlap_delta_bps >= 0.8:
            cost -= 8
            
        # B. Queue pressure penalty
        if queue_wait_ms > 50:
            cost -= 12
            reasons.append("QUEUE_PRESSURE")
        elif queue_wait_ms >= 30:
            cost -= 8
        elif queue_wait_ms >= 15:
            cost -= 4
            
        # C. Cap-hit penalty
        if cap_hit:
            cost -= 4
            reasons.append("CAP_HIT_ACTIVE")
            
        return cost

    def _deferred_opportunity_value(
        self,
        deferred_alpha_bps: Optional[float],
        reasons: list
    ) -> float:
        val = 0.0
        if deferred_alpha_bps is None or deferred_alpha_bps < 0.5:
            return val
            
        if deferred_alpha_bps > 3.0:
            val = 28
            reasons.append("HIGH_DEFERRED_ALPHA")
        elif deferred_alpha_bps >= 2.0:
            val = 20
            reasons.append("HIGH_DEFERRED_ALPHA")
        elif deferred_alpha_bps >= 1.0:
            val = 12
        else: # 0.5 to 1.0
            val = 6
            
        return val

    def _capacity_utilization(
        self,
        concurrent_intent_count: int,
        cap_hit: bool,
        reasons: list
    ) -> float:
        util = 0.0
        if concurrent_intent_count >= 5:
            util += 16
            reasons.append("HIGH_UTILIZATION")
        elif concurrent_intent_count == 4:
            util += 12
        elif concurrent_intent_count == 3:
            util += 8
        elif concurrent_intent_count == 2:
            util += 4
            
        if cap_hit:
            util += 4
            
        return util

    def evaluate(
        self,
        sector: str,
        current_live_cap: int,
        concurrent_intent_count: int,
        cap_hit: bool,
        overlap_delta_bps: float,
        queue_wait_ms: float,
        deferred_alpha_bps: Optional[float]
    ) -> Dict[str, Any]:
        """
        Layer 1 & 2 implementation.
        Computes the recommended capacity state purely based on current event telemetry,
        then smooths it using a 20-intent rolling window.
        """
        reasons = []
        
        congestion = self._congestion_cost(overlap_delta_bps, queue_wait_ms, cap_hit, reasons)
        deferred_val = self._deferred_opportunity_value(deferred_alpha_bps, reasons)
        utilization = self._capacity_utilization(concurrent_intent_count, cap_hit, reasons)
        
        stateless_score = congestion + deferred_val + utilization
        
        # Stateless State Thresholds
        if stateless_score >= 12:
            stateless_state = "EXPAND"
        elif stateless_score >= -8:
            stateless_state = "HOLD"
        else:
            stateless_state = "CONTRACT"
            
        # Optional deduplication of reasons
        reasons = list(set(reasons))
        if congestion == 0:
            reasons.append("LOW_CONGESTION")
            
        # Stateless Shadow Cap Recommendation
        if sector == "BANKING":
            if stateless_state == "EXPAND":
                stateless_shadow_cap = 4
            elif stateless_state == "HOLD":
                stateless_shadow_cap = 3
            else: # CONTRACT
                stateless_shadow_cap = 2
        else:
            if stateless_state == "EXPAND":
                stateless_shadow_cap = current_live_cap + 1
            else:
                stateless_shadow_cap = current_live_cap
                
        # --- Layer 2: Rolling Memory ---
        self._history[sector].append((stateless_score, stateless_shadow_cap))
        
        hist = self._history[sector]
        if len(hist) < 5:
            final_score = float(stateless_score)
            final_state = stateless_state
            final_shadow_cap = float(stateless_shadow_cap)
        else:
            avg_score = sum(item[0] for item in hist) / len(hist)
            avg_shadow_cap_val = sum(item[1] for item in hist) / len(hist)
            
            if avg_score >= 12:
                final_state = "EXPAND"
            elif avg_score >= -8:
                final_state = "HOLD"
            else:
                final_state = "CONTRACT"
                
            final_score = float(avg_score)
            final_shadow_cap = float(round(avg_shadow_cap_val))

        # Phase 9B: Update Banking Live Cap
        if sector == "BANKING":
            effective_cap = self._update_banking_live_cap(final_state)
        else:
            effective_cap = current_live_cap

        return {
            "sector_capacity_score": final_score,
            "sector_capacity_state": final_state,
            "sector_capacity_shadow_cap": final_shadow_cap,
            "sector_capacity_reason_codes": reasons,
            "sector_congestion_cost_bps": congestion,
            "sector_deferred_opportunity_bps": deferred_val,
            "effective_live_cap": effective_cap
        }
