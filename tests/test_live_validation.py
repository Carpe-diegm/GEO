import pytest
from datetime import datetime, timezone
from backend.app.core.live.shadow_execution import ShadowExecutionEngine
from backend.app.core.live.live_data_checks import LiveDataValidator
from backend.app.core.live.failure_simulator import FailureSimulator

def test_shadow_execution_latency_penalty():
    engine = ShadowExecutionEngine()
    decision = {"decision_id": "test1", "symbol": "TCS", "action": "BUY"}
    
    res = engine.simulate_live_fill(decision, injected_latency_ms=500.0)
    assert res["decision_id"] == "test1"
    assert res["latency_ms"] == 500.0
    assert res["expected_slippage"] > 0.0 # Latency penalty applied

def test_execution_drift_alert():
    engine = ShadowExecutionEngine()
    # Assume config drift_threshold = 0.002
    res = engine.analyze_execution_drift("test2", simulated_price=100.0, actual_price=100.5)
    
    assert res["drift_pct"] == 0.005 # 0.5%
    assert res["alert_triggered"] is True

def test_live_data_feed_health():
    now = datetime.now(timezone.utc)
    res = LiveDataValidator.validate_feed_health(now)
    assert res["status"] == "HEALTHY"
    assert res["force_hold"] is False

def test_failure_simulator_stale_data():
    state = {"api_failure": False}
    state = FailureSimulator.inject_failures(state, scenario="STALE_DATA")
    assert state["api_failure"] is True
