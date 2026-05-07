import pytest
from datetime import datetime, timezone, timedelta
from backend.app.models.execution import TradeIntent
from backend.app.core.execution.validator import PreTradeValidator
from backend.app.adapters.zerodha.client import ZerodhaClient

def test_intent_expiry():
    intent = TradeIntent(expires_at=datetime.now(timezone.utc) - timedelta(seconds=10))
    assert intent.is_expired() is True
    
    intent_valid = TradeIntent(expires_at=datetime.now(timezone.utc) + timedelta(seconds=60))
    assert intent_valid.is_expired() is False

def test_pre_trade_validator_slippage_guard():
    config = {"max_expected_slippage": 1.0, "impact_factor": 0.001}
    validator = PreTradeValidator(config)
    
    intent = TradeIntent(qty=50000, decision_price=100.0, expires_at=datetime.now(timezone.utc) + timedelta(minutes=1))
    market_snap = {"ask": 100.5, "bid": 100.0, "avg_volume_5min": 10000}
    
    res = validator.validate_intent(intent, market_snap, {}, [])
    assert res["valid"] is False
    assert "EXPECTED_SLIPPAGE_TOO_HIGH" in res["reason_codes"]
    assert "ORDER_SIZE_EXCEEDS_VOLUME_CAP" in res["reason_codes"]

def test_broker_adapter_checksum():
    client = ZerodhaClient("mock", "mock")
    
    with pytest.raises(ValueError, match="Quantity must be > 0"):
        client.place_order("id1", "TCS", 0, "BUY", "LIMIT", 100.0)
        
    with pytest.raises(ValueError, match="Symbol is required"):
        client.place_order("id2", "", 10, "BUY", "LIMIT", 100.0)
