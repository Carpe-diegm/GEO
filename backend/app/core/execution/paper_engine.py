from dataclasses import dataclass

@dataclass
class PaperFill:
    status: str
    filled_qty: int
    remaining_qty: int
    avg_fill_price: float
    slippage: float
    latency_ms: int

class PaperExecutionEngine:

    def __init__(self, config, slippage_model):
        self.latency_ms = config.get("latency_ms", 300)
        self.slippage_model = slippage_model

    def simulate_execution(self, intent, market_snapshot) -> PaperFill:
        best_ask = market_snapshot.get("ask", 0.0)
        spread = market_snapshot.get("spread", 0.5)

        slippage = self.slippage_model.estimate(intent, market_snapshot)

        fill_price = best_ask + spread + slippage

        filled_qty = int(intent.qty * 0.5)  # simulate partial fill
        remaining = intent.qty - filled_qty

        return PaperFill(
            status="PARTIAL" if remaining > 0 else "FILLED",
            filled_qty=filled_qty,
            remaining_qty=remaining,
            avg_fill_price=fill_price,
            slippage=slippage,
            latency_ms=self.latency_ms
        )
