import pytest
from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timezone

from backend.app.core.execution.router import ExecutionRouter, SystemMode
from backend.app.core.safety.rollback_monitor import RollbackMonitor, LiveExecutionObservation
from backend.app.core.utils.market_phase import MarketPhase

@pytest.fixture
def mock_deps():
    validator = MagicMock()
    validator.validate_intent.return_value = {"valid": True, "reason_codes": []}
    
    paper_broker = AsyncMock()
    paper_broker.place_order.return_value = {
        "status": "FILLED",
        "fill_price": 100.0,
        "simulated_slippage_bps": 10.0
    }
    
    live_broker = MagicMock()
    live_broker.place_order.return_value = {
        "status": "FILLED",
        "fill_price": 101.0,
        "actual_slippage_bps": 25.0, # > 2x paper
        "latency_ms": 150.0
    }
    
    monitor = RollbackMonitor()
    
    return validator, paper_broker, live_broker, monitor

@pytest.mark.asyncio
async def test_shadow_truth_mandatory(mock_deps):
    """
    1. Shadow truth test:
    Live order cannot be submitted unless paper fill exists.
    Verify that paper_broker.place_order is called BEFORE live_broker.place_order.
    """
    validator, paper, live, monitor = mock_deps
    router = ExecutionRouter(validator, paper, live, monitor)
    
    intent = MagicMock()
    intent.intent_id = "test-id"
    intent.symbol = "RELIANCE"
    intent.action = "BUY"
    intent.qty = 10
    intent.decision_price = 100.0
    
    # We'll use a side effect to check the call order
    call_order = []
    paper.place_order.side_effect = lambda *args, **kwargs: call_order.append("paper") or {"fill_price": 100, "simulated_slippage_bps": 10}
    live.place_order.side_effect = lambda *args, **kwargs: call_order.append("live") or {"fill_price": 101}
    
    await router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
    
    assert call_order == ["paper", "live"]

@pytest.mark.asyncio
async def test_rollback_trigger_on_consecutive_slippage(mock_deps):
    """
    2. Rollback trigger test:
    3 consecutive slippage divergence breaches (> 2x paper) -> GLOBAL_PAPER_FALLBACK
    """
    validator, paper, live, monitor = mock_deps
    router = ExecutionRouter(validator, paper, live, monitor)
    
    intent = MagicMock(intent_id="id", symbol="RELIANCE", action="BUY", qty=1, decision_price=100)
    
    # Exec 1
    res1 = await router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
    assert res1["rollback_decision"]["action"] == "NONE"
    
    # Exec 2
    res2 = await router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
    assert res2["rollback_decision"]["action"] == "NONE"
    
    # Exec 3 -> Should trigger
    res3 = await router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
    assert res3["rollback_decision"]["action"] == "GLOBAL_PAPER_FALLBACK"
    assert "CONSECUTIVE_SLIPPAGE_BREACH" in res3["rollback_decision"]["reason_codes"]
    
    # Exec 4 -> Should skip due to active fallback
    res4 = await router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
    assert res4["status"] == "SKIPPED"
    assert "GLOBAL_PAPER_FALLBACK_ACTIVE" in res4["reason_codes"]

@pytest.mark.asyncio
async def test_live_blackout_enforcement(mock_deps, monkeypatch):
    """
    3. Blackout enforcement test:
    09:15–09:29 live intent never reaches broker.
    """
    validator, paper, live, monitor = mock_deps
    router = ExecutionRouter(validator, paper, live, monitor)
    
    # Mock market phase to be OPEN
    monkeypatch.setattr("backend.app.core.execution.router.get_market_phase", lambda: MarketPhase.OPEN)
    
    intent = MagicMock(intent_id="id", symbol="RELIANCE", action="BUY", qty=1, decision_price=100)
    
    result = await router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
    
    assert result["status"] == "SKIPPED"
    assert "MARKET_PHASE_BLACKOUT" in result["reason_codes"]
    live.place_order.assert_not_called()
