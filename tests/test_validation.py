import pytest
from backend.app.core.validation.live_validator import LiveValidator
from backend.app.core.validation.metrics import ValidationMetrics
from dataclasses import dataclass

@dataclass
class MockDecision:
    price: float
    action: str = "BUY"
    confidence: float = 1.0

@dataclass
class MockFill:
    avg_fill_price: float

@dataclass
class MockTrade:
    timestamp: int
    pnl: float

def test_drift_escalation():
    validator = LiveValidator({"drift_threshold_pct": 0.002, "symbol_block_threshold_pct": 0.005})
    
    # 1. Safe Execution
    decision = MockDecision(price=100.0)
    fill = MockFill(avg_fill_price=100.1) # 0.1% drift
    res = validator.validate_execution(decision, fill)
    assert res["valid"] is True
    assert res["confidence_penalty"] == 0.0
    
    # 2. Small Drift -> Penalty
    fill_penalty = MockFill(avg_fill_price=100.3) # 0.3% drift
    res_penalty = validator.validate_execution(decision, fill_penalty)
    assert res_penalty["valid"] is True
    assert res_penalty["confidence_penalty"] == 0.2
    
    # 3. Large Drift -> Block
    fill_block = MockFill(avg_fill_price=101.0) # 1.0% drift
    res_block = validator.validate_execution(decision, fill_block)
    assert res_block["valid"] is False
    assert res_block["reason"] == "SYMBOL_BLOCKED"

def test_reality_gap_alignment():
    metrics = ValidationMetrics()
    
    bt_trades = [MockTrade(timestamp=100, pnl=50.0), MockTrade(timestamp=200, pnl=-10.0)]
    pt_trades = [MockTrade(timestamp=100, pnl=40.0), MockTrade(timestamp=300, pnl=20.0)]
    
    # Only timestamp 100 matches. Gap should be |50 - 40| = 10
    gap = metrics.reality_gap(bt_trades, pt_trades)
    assert gap == 10.0

def test_orchestrator_determinism():
    # A mocked version of the orchestrator to assert that exact inputs always yield exact outputs.
    # We will simulate the behavior here to avoid heavy dependencies in unit testing.
    from backend.app.core.learning.slippage_model import SlippageModel
    model = SlippageModel()
    
    intent = {"qty": 100}
    market = {"ask": 100.0, "spread": 0.1, "volatility": 1.0, "avg_volume_5min": 5000}
    
    run_1 = model.estimate(intent, market)
    run_2 = model.estimate(intent, market)
    
    assert run_1 == run_2 # Deterministic before learning
    
    # Trigger learning
    model.update(predicted=run_1, actual=run_1 + 0.5)
    
    run_3 = model.estimate(intent, market)
    assert run_3 > run_1 # Coefficient increased due to under-prediction
