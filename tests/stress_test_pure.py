import asyncio
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional

# ── Mocking logic for the script ───────────────────────────────────────────

class MarketPhase:
    OPEN = "OPEN"
    NORMAL = "NORMAL"

class SystemMode:
    LIVE_TRADING = "LIVE_TRADING"
    PAPER_TRADING = "PAPER_TRADING"

@dataclass
class Intent:
    intent_id: str
    symbol: str
    action: str
    qty: int
    decision_price: float
    client_order_id: str = "mock-client-id"

@dataclass
class LiveExecutionObservation:
    intent_id: str
    symbol: str
    paper_fill_price: float
    live_fill_price: float
    paper_slippage_bps: float
    live_slippage_bps: float
    broker_latency_ms: int
    timestamp: datetime = datetime.now(timezone.utc)

@dataclass
class RollbackDecision:
    triggered: bool
    action: str
    reason_codes: List[str]

class RollbackMonitor:
    def __init__(self):
        self.slippage_counters = {}
        self.latency_counter = 0
        self.is_global_fallback = False

    def record_fill(self, obs: LiveExecutionObservation) -> RollbackDecision:
        if self.is_global_fallback:
            return RollbackDecision(True, "GLOBAL_PAPER_FALLBACK", ["ALREADY_IN_FALLBACK"])
        
        reasons = []
        action = "NONE"
        if obs.live_slippage_bps > (obs.paper_slippage_bps * 2.0):
            self.slippage_counters[obs.symbol] = self.slippage_counters.get(obs.symbol, 0) + 1
        else:
            self.slippage_counters[obs.symbol] = 0
        
        if self.slippage_counters.get(obs.symbol, 0) >= 3:
            action = "GLOBAL_PAPER_FALLBACK"
            reasons.append("CONSECUTIVE_SLIPPAGE_BREACH")

        if obs.broker_latency_ms > 500:
            self.latency_counter += 1
        else:
            self.latency_counter = 0
        
        if self.latency_counter >= 2:
            action = "GLOBAL_PAPER_FALLBACK"
            reasons.append("CONSECUTIVE_LATENCY_BREACH")

        if action == "GLOBAL_PAPER_FALLBACK":
            self.is_global_fallback = True
            return RollbackDecision(True, action, reasons)
        return RollbackDecision(False, "NONE", [])

    def trigger_ghost_trade_fallback(self) -> RollbackDecision:
        self.is_global_fallback = True
        return RollbackDecision(True, "GLOBAL_PAPER_FALLBACK", ["GHOST_TRADE_DETECTED"])

class ExecutionRouter:
    def __init__(self, monitor):
        self.monitor = monitor
        self.current_phase = MarketPhase.NORMAL

    async def execute(self, intent, system_mode):
        if system_mode == SystemMode.LIVE_TRADING and self.current_phase == MarketPhase.OPEN:
            return {"status": "SKIPPED", "reason_codes": ["MARKET_PHASE_BLACKOUT"]}
        
        # Shadow Paper Fill
        paper_fill = {"fill_price": 100.0, "simulated_slippage_bps": 10.0}
        
        if self.monitor.is_global_fallback:
            return {"status": "SKIPPED", "reason_codes": ["GLOBAL_PAPER_FALLBACK_ACTIVE"]}

        # Live Fill (Simulated by the test)
        return {"status": "FILLED", "paper_shadow": paper_fill}

# ── Stress Test Runner ─────────────────────────────────────────────────────

async def run_stress_test():
    monitor = RollbackMonitor()
    router = ExecutionRouter(monitor)
    intent = Intent("id-1", "HDFCBANK", "BUY", 10, 100.0)

    print("--- Phase 6 Stress Test ---")

    # Scenario 1: 3x Slippage Breach
    print("\nScenario 1: Testing 3x Slippage Breach...")
    for i in range(3):
        res = await router.execute(intent, SystemMode.LIVE_TRADING)
        # Simulate breach in observation
        obs = LiveExecutionObservation("id", "HDFCBANK", 100, 101, 10.0, 25.0, 100)
        decision = monitor.record_fill(obs)
        print(f"  Trade {i+1}: Rollback Action = {decision.action}")
    
    # Scenario 2: Latency Breach
    print("\nScenario 2: Testing 2x Latency Breach...")
    monitor = RollbackMonitor() # Reset
    router.monitor = monitor
    for i in range(2):
        res = await router.execute(intent, SystemMode.LIVE_TRADING)
        obs = LiveExecutionObservation("id", "HDFCBANK", 100, 100, 10.0, 10.0, 600)
        decision = monitor.record_fill(obs)
        print(f"  Trade {i+1}: Rollback Action = {decision.action}")

    # Scenario 3: Ghost Trade
    print("\nScenario 3: Testing Ghost Trade...")
    monitor = RollbackMonitor() # Reset
    router.monitor = monitor
    decision = monitor.trigger_ghost_trade_fallback()
    print(f"  Action = {decision.action} | Reason = {decision.reason_codes}")

    # Scenario 4: Blackout
    print("\nScenario 4: Testing 09:29:59 Blackout...")
    router.current_phase = MarketPhase.OPEN
    res = await router.execute(intent, SystemMode.LIVE_TRADING)
    print(f"  Result Status = {res['status']} | Reason = {res['reason_codes']}")

if __name__ == "__main__":
    asyncio.run(run_stress_test())
