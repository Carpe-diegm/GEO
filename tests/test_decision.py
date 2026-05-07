import pytest
from datetime import datetime, timezone
from backend.app.core.decision.engine import DecisionEngine

def test_circuit_breaker_priority():
    # Simulate all failures at once
    data_state = {
        "api_failure": True,
        "drift_status": "CRITICAL",
        "data_sufficient": False,
        "indicators_missing": True
    }
    result = DecisionEngine.evaluate_circuit_breaker("TCS", data_state)
    assert result["system_state"] == "DEGRADED"
    assert result["reason_code"] == "API_FAILURE" # Should pick highest priority

def test_recovery_cycles():
    # Must have 3 valid cycles to recover
    # Assume currently degraded
    
    # Cycle 1
    result1 = DecisionEngine.evaluate_circuit_breaker("WIPRO", {"data_sufficient": True})
    assert result1["system_state"] == "DEGRADED"
    assert result1["reason_code"] == "AWAITING_RECOVERY"
    
    # Cycle 2
    result2 = DecisionEngine.evaluate_circuit_breaker("WIPRO", {"data_sufficient": True})
    assert result2["system_state"] == "DEGRADED"
    
    # Cycle 3 (Recovery)
    result3 = DecisionEngine.evaluate_circuit_breaker("WIPRO", {"data_sufficient": True})
    assert result3["system_state"] == "OK"

def test_cooldown_isolation():
    current_time = datetime.now(timezone.utc)
    DecisionEngine._set_cooldown("HDFC", "1m", current_time)
    
    assert DecisionEngine._is_cooldown_active("HDFC", "1m", current_time) is True
    # Ensure isolation
    assert DecisionEngine._is_cooldown_active("RELIANCE", "1m", current_time) is False
    assert DecisionEngine._is_cooldown_active("HDFC", "5m", current_time) is False
