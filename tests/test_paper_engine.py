import pytest
from dataclasses import dataclass
from backend.app.core.execution.paper_engine import PaperExecutionEngine

class MockSlippageModel:
    def estimate(self, intent, market_snapshot):
        return 0.15

@dataclass
class MockIntent:
    qty: int

def test_partial_fill():
    config = {"latency_ms": 100}
    mock_slippage = MockSlippageModel()
    engine = PaperExecutionEngine(config, mock_slippage)
    
    intent = MockIntent(qty=100)
    market = {"ask": 3850.0, "spread": 0.5}
    
    fill = engine.simulate_execution(intent, market)

    assert fill.filled_qty > 0
    assert fill.remaining_qty >= 0
    assert fill.status == "PARTIAL"
    assert fill.avg_fill_price == 3850.65 # ask + spread + slippage
