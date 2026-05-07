import yaml
from typing import Dict, Any

class ExecutionEngine:
    def __init__(self):
        with open("backend/backtest_config.yaml", "r") as f:
            self.config = yaml.safe_load(f)["execution"]

    def simulate_fill(self, action: str, price: float, order_size: int, avg_volume_5min: int, volatility_adjustment: float = 0.0) -> Dict[str, Any]:
        """
        Calculates execution realism including slippage, latency, and liquidity constraints.
        """
        # 1. Latency Breakdown
        latency_breakdown = self.config["latency_ms"]
        total_latency = sum(latency_breakdown.values())
        
        if total_latency > self.config["max_latency_threshold_ms"]:
            return {"status": "MISSED", "reason": "LATENCY_THRESHOLD_EXCEEDED"}

        # 2. Liquidity Constraint
        if order_size > avg_volume_5min:
            # Partial Fill Simulation (For MVP, just reject if completely illiquid)
            if avg_volume_5min <= 0:
                return {"status": "REJECTED", "reason": "ZERO_LIQUIDITY"}
            
            # Allow partial up to avg_volume
            filled_qty = avg_volume_5min
            status = "PARTIAL"
        else:
            filled_qty = order_size
            status = "FILLED"

        # 3. Dynamic Slippage Model
        base_spread = self.config["base_spread_pct"] * price
        impact = (filled_qty / max(avg_volume_5min, 1)) * self.config["impact_factor"] * price
        
        total_slippage = base_spread + impact + volatility_adjustment
        
        # Apply slippage directionally
        fill_price = price + total_slippage if action == "BUY" else price - total_slippage

        return {
            "status": status,
            "fill_price": fill_price,
            "filled_qty": filled_qty,
            "slippage_amount": total_slippage,
            "latency_breakdown": latency_breakdown,
            "total_latency_ms": total_latency
        }
