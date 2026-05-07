import random
from dataclasses import dataclass, asdict
from datetime import datetime, timezone


@dataclass
class PaperFill:
    status: str
    fill_price: float
    requested_qty: int
    filled_qty: int
    remaining_qty: int
    simulated_slippage_bps: float
    latency_ms: int
    timestamp: datetime


class PaperBrokerAdapter:
    """
    Simulates broker semantics (fill, slippage, latency) without placing real orders.
    Acts as a drop-in replacement for ZerodhaClient inside the ExecutionRouter.
    Source of truth for fill prices: simulated_fill_price (not decision_price).
    """

    def __init__(self, base_latency_ms: int = 120):
        self.base_latency_ms = base_latency_ms

    async def place_order(self, intent, market_snapshot: dict) -> dict:
        bid = market_snapshot["bid"]
        ask = market_snapshot["ask"]
        spread = ask - bid
        mid = (bid + ask) / 2

        # Simulate realistic network jitter
        latency_ms = self.base_latency_ms + random.randint(0, 80)

        # Slippage = 25% of spread (conservative model; SlippageModel refines this)
        simulated_slippage = spread * 0.25

        if intent.action == "BUY":
            fill_price = ask + simulated_slippage
        else:
            fill_price = bid - simulated_slippage

        slippage_bps = ((abs(fill_price - mid)) / mid) * 10_000

        fill = PaperFill(
            status="FILLED",
            fill_price=round(fill_price, 6),
            requested_qty=intent.qty,
            filled_qty=intent.qty,
            remaining_qty=0,
            simulated_slippage_bps=round(slippage_bps, 4),
            latency_ms=latency_ms,
            timestamp=datetime.now(timezone.utc),
        )

        return asdict(fill)
