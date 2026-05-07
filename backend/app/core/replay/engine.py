from typing import List, Dict, Any
from datetime import datetime, timezone
from backend.app.core.decision.engine import DecisionEngine

class ReplayEngine:
    """
    State-Continuous Replay Engine with Clock Control
    """
    def __init__(self):
        self.replay_timestamp: datetime = None
        self.event_queue = []
        self.portfolio_state = {"total_capital": 10000.0, "used_capital": 0.0, "drawdown": 0.0}

    def ingest_historical_candles(self, candles: List[Dict[str, Any]]):
        """
        Enforce candle arrival order
        """
        for candle in candles:
            self.event_queue.append({
                "type": "CANDLE",
                "timestamp": candle["timestamp"],
                "data": candle
            })
            
        # Sort queue to simulate true timeline
        self.event_queue.sort(key=lambda x: x["timestamp"])

    def run_replay(self) -> List[Dict[str, Any]]:
        decisions = []
        
        for event in self.event_queue:
            self.replay_timestamp = event["timestamp"]
            
            if event["type"] == "CANDLE":
                # 1. Fetch from Feature Store (Temporal Integrity Rule)
                # Ensure no recompute rule
                feature_row = {"symbol": "TCS", "sma20": 100} # Stub
                
                # 2. Run Decision Engine with NO Recompute
                decision = DecisionEngine.compute_decision(
                    symbol="TCS",
                    timeframe="1m",
                    signals=[{"type": "bullish_crossover", "strength": 0.8, "quality_score": 0.9}],
                    regime={"regime": "TRENDING"},
                    risk_profile={"allowed": True},
                    circuit_breaker_state={"allowed": True},
                    decision_latency_ms=50.0,
                    news_impact=0.0,
                    portfolio_snapshot=self.portfolio_state,
                    raw_feature_ref=1,
                    raw_event_ids=[]
                )
                decisions.append(decision)
                
                # 3. State Continuity (Portfolio)
                if decision["action"] == "BUY":
                    self.portfolio_state["used_capital"] += 1000.0
                    
        return decisions
