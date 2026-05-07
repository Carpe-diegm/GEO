import pytest
from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timezone
import asyncio

from backend.app.core.execution.router import ExecutionRouter, SystemMode
from backend.app.core.safety.rollback_monitor import RollbackMonitor, LiveExecutionObservation
from backend.app.core.utils.market_phase import MarketPhase

class StressTestRunner:
    def __init__(self):
        self.validator = MagicMock()
        self.validator.validate_intent.return_value = {"valid": True, "reason_codes": []}
        
        self.paper_broker = AsyncMock()
        self.paper_broker.place_order.return_value = {
            "status": "FILLED",
            "fill_price": 100.0,
            "simulated_slippage_bps": 10.0
        }
        
        self.live_broker = MagicMock()
        self.monitor = RollbackMonitor()
        self.router = ExecutionRouter(self.validator, self.paper_broker, self.live_broker, self.monitor)

    async def run_scenario_1_slippage_breach(self):
        """3 consecutive slippage breaches (> 2x paper)"""
        intent = MagicMock(intent_id="id-1", symbol="HDFCBANK", action="BUY", qty=1, decision_price=100)
        self.live_broker.place_order.return_value = {"status": "FILLED", "fill_price": 101, "actual_slippage_bps": 25.0}
        
        print("\n[Scenario 1] Testing 3x Slippage Breach...")
        for i in range(3):
            res = await self.router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
            print(f"  Trade {i+1}: Action = {res['rollback_decision']['action']}")
        
        assert self.monitor.is_global_fallback is True
        print("  RESULT: Global Fallback Triggered Correctly.")

    async def run_scenario_2_latency_breach(self):
        """2 consecutive latency > 500ms"""
        self.monitor = RollbackMonitor() # Reset
        self.router.rollback_monitor = self.monitor
        intent = MagicMock(intent_id="id-2", symbol="HDFCBANK", action="BUY", qty=1, decision_price=100)
        self.live_broker.place_order.return_value = {"status": "FILLED", "fill_price": 100, "latency_ms": 600}
        
        print("\n[Scenario 2] Testing 2x Latency Breach (> 500ms)...")
        for i in range(2):
            res = await self.router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
            print(f"  Trade {i+1}: Action = {res['rollback_decision']['action']}")
        
        assert self.monitor.is_global_fallback is True
        print("  RESULT: Global Fallback Triggered Correctly.")

    async def run_scenario_3_ghost_trade(self):
        """Manual trigger of ghost trade fallback"""
        self.monitor = RollbackMonitor() # Reset
        self.router.rollback_monitor = self.monitor
        
        print("\n[Scenario 3] Testing Ghost Trade Fallback...")
        decision = self.monitor.trigger_ghost_trade_fallback()
        print(f"  Decision: {decision.action} | Reasons: {decision.reason_codes}")
        
        assert self.monitor.is_global_fallback is True
        print("  RESULT: Global Fallback Triggered Correctly.")

    async def run_scenario_4_blackout_edge_case(self, monkeypatch):
        """09:29:59 IST intent blocked"""
        self.monitor = RollbackMonitor()
        self.router.rollback_monitor = self.monitor
        
        print("\n[Scenario 4] Testing 09:29:59 Blackout...")
        # Simulate OPEN phase
        monkeypatch.setattr("backend.app.core.execution.router.get_market_phase", lambda: MarketPhase.OPEN)
        
        intent = MagicMock(intent_id="id-3", symbol="HDFCBANK", action="BUY", qty=1, decision_price=100)
        res = await self.router.execute(intent, {}, SystemMode.LIVE_TRADING, {}, [])
        
        print(f"  Status: {res['status']} | Reason: {res['reason_codes']}")
        assert res["status"] == "SKIPPED"
        print("  RESULT: Intent Blocked Correctly.")

@pytest.mark.asyncio
async def test_full_stress_suite(monkeypatch):
    runner = StressTestRunner()
    await runner.run_scenario_1_slippage_breach()
    await runner.run_scenario_2_latency_breach()
    await runner.run_scenario_3_ghost_trade()
    await runner.run_scenario_4_blackout_edge_case(monkeypatch)

if __name__ == "__main__":
    # Manual run support
    asyncio.run(test_full_stress_suite(None))
