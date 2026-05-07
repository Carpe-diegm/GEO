import pytest
from backend.app.core.backtest.execution_engine import ExecutionEngine
from backend.app.core.backtest.runner import BacktestRunner
from datetime import datetime

def test_slippage_and_latency_execution():
    engine = ExecutionEngine()
    
    # Normal execution
    res1 = engine.simulate_fill(action="BUY", price=100.0, order_size=10, avg_volume_5min=1000)
    assert res1["status"] == "FILLED"
    assert res1["fill_price"] > 100.0 # Slippage applied
    assert res1["total_latency_ms"] == 65.0
    
    # Illiquid execution
    res2 = engine.simulate_fill(action="BUY", price=100.0, order_size=5000, avg_volume_5min=100)
    assert res2["status"] == "PARTIAL"
    assert res2["filled_qty"] == 100 # Capped by volume
    assert res2["slippage_amount"] > res1["slippage_amount"] # Higher impact

def test_event_loop_priority():
    runner = BacktestRunner()
    t1 = datetime(2023, 1, 1, 10, 0, 0)
    
    # Add out of order but same timestamp
    runner.add_event(t1, "PORTFOLIO_UPDATE", {})
    runner.add_event(t1, "MARKET_DATA", {"symbol": "TCS", "close": 100})
    runner.add_event(t1, "EXECUTION", {"symbol": "TCS", "action": "BUY"})
    
    # Pop should strictly follow priority: 1. MARKET_DATA, 5. EXECUTION, 6. PORTFOLIO_UPDATE
    ev1 = runner.event_queue[0]
    assert ev1[2] == "MARKET_DATA"
