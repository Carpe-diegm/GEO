from dataclasses import dataclass
from typing import Dict, List, Literal, Any

@dataclass
class DecisionScore:
    total_score: int
    action: Literal["LIVE", "WATCH", "SKIP"]
    component_scores: Dict[str, int]
    reason_codes: List[str]

class DecisionScoringEngine:
    """
    Evaluates candidate signals on 5 dimensions:
    1. Signal Quality (0-25)
    2. Regime Fit (0-20)
    3. Risk Quality (0-20)
    4. Execution Feasibility (0-20)
    5. Portfolio Context (0-15)
    """
    
    def __init__(self):
        pass

    def evaluate(
        self,
        intent: Any,
        regime_state: str,
        adaptive_multiplier: float,
        concurrent_banking_count: int,
        live_slippage_bps: float
    ) -> DecisionScore:
        
        reason_codes = []
        
        # 1. Signal Quality (0-25)
        # Using existing signal payload from intent
        signal_score = 15 # Default conservative
        if hasattr(intent, "confidence"):
            if intent.confidence > 0.8:
                signal_score = 25
                reason_codes.append("HIGH_CONFIDENCE_SIGNAL")
            elif intent.confidence > 0.6:
                signal_score = 18
            else:
                signal_score = 10
        else:
            reason_codes.append("SIGNAL_CONFIDENCE_MISSING")

        # 2. Regime Fit (0-20)
        regime_score = 10
        if regime_state == "TRENDING":
            regime_score = 20
            reason_codes.append("REGIME_MATCH_TRENDING")
        elif regime_state == "LOW_VOL":
            regime_score = 5
            reason_codes.append("REGIME_MISMATCH_LOW_VOL")

        # 3. Risk Quality (0-20)
        risk_score = 10 # Default neutral
        # Infer risk reward if we have stop and target
        if hasattr(intent, "decision_price") and hasattr(intent, "stop_price") and hasattr(intent, "target_price"):
            try:
                risk = abs(intent.decision_price - intent.stop_price)
                reward = abs(intent.target_price - intent.decision_price)
                if risk > 0:
                    rr = reward / risk
                    if rr > 2.0:
                        risk_score = 20
                        reason_codes.append("STRONG_RISK_REWARD")
                    elif rr > 1.0:
                        risk_score = 15
                    else:
                        risk_score = 5
                        reason_codes.append("POOR_RISK_REWARD")
            except Exception:
                reason_codes.append("RISK_DATA_PARTIAL")
        else:
             reason_codes.append("RISK_DATA_PARTIAL")

        # 4. Execution Feasibility (0-20)
        # Driven by Phase 6.2 Adaptive multiplier and recent slippage
        exec_score = 10
        if adaptive_multiplier >= 1.0:
            exec_score = 20
        elif adaptive_multiplier >= 0.5:
            exec_score = 15
        elif adaptive_multiplier < 0.4:
            exec_score = 5
            reason_codes.append("EXECUTION_FEASIBILITY_LOW")

        # 5. Portfolio Context (0-15)
        # Driven by Phase 7 capital contention (e.g., banking limit)
        port_score = 15
        if concurrent_banking_count >= 3:
            port_score = 0
            reason_codes.append("PORTFOLIO_CONGESTED")
        elif concurrent_banking_count == 2:
            port_score = 8
            reason_codes.append("PORTFOLIO_PARTIAL_CONGESTION")

        total = signal_score + regime_score + risk_score + exec_score + port_score
        
        if total >= 70:
            action = "LIVE"
        elif total >= 55:
            action = "WATCH"
        else:
            action = "SKIP"

        return DecisionScore(
            total_score=total,
            action=action,
            component_scores={
                "signal": signal_score,
                "regime": regime_score,
                "risk": risk_score,
                "execution": exec_score,
                "portfolio": port_score
            },
            reason_codes=reason_codes
        )
