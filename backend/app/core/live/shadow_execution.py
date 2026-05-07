import yaml
from typing import Dict, Any

class ShadowExecutionEngine:
    def __init__(self):
        with open("backend/live_config.yaml", "r") as f:
            self.config = yaml.safe_load(f)["shadow_execution"]

    @staticmethod
    def _fetch_latest_snapshot(symbol: str) -> Dict[str, Any]:
        """
        Stub for Redis cached latest tick
        """
        return {"bid": 100.0, "ask": 100.1, "ltp": 100.05, "volume": 5000}

    def simulate_live_fill(self, decision: Dict[str, Any], injected_latency_ms: float = 0.0) -> Dict[str, Any]:
        """
        Shadow executes using live bid/ask spread and realistic latency injections.
        """
        symbol = decision["symbol"]
        action = decision["action"]
        
        snapshot = self._fetch_latest_snapshot(symbol)
        
        # Simulate slippage using actual order book spread
        base_price = snapshot["ask"] if action == "BUY" else snapshot["bid"]
        spread = snapshot["ask"] - snapshot["bid"]
        
        # Inject latency penalty (e.g. price moved against us by 10% of spread per 100ms)
        latency_penalty = (injected_latency_ms / 100.0) * (spread * 0.1)
        
        simulated_fill_price = base_price + latency_penalty if action == "BUY" else base_price - latency_penalty
        
        return {
            "decision_id": decision["decision_id"],
            "simulated_price": simulated_fill_price,
            "latency_ms": injected_latency_ms,
            "expected_slippage": abs(simulated_fill_price - snapshot["ltp"])
        }

    def analyze_execution_drift(self, decision_id: str, simulated_price: float, actual_price: float) -> Dict[str, Any]:
        drift = actual_price - simulated_price
        drift_pct = abs(drift) / simulated_price
        
        alert = False
        if drift_pct > self.config["drift_threshold_pct"]:
            alert = True
            
        return {
            "decision_id": decision_id,
            "drift_amount": drift,
            "drift_pct": drift_pct,
            "alert_triggered": alert
        }
