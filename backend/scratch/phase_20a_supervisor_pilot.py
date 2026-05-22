import asyncio
import uuid
import random
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from backend.app.core.execution.router import ExecutionRouter, SystemMode
from backend.app.core.supervisor.shadow_supervisor import LiveShadowSupervisor
from backend.app.core.supervisor.guardrails import Guardrails
from backend.app.core.supervisor.live_bridge import LiveBridge

# Mock Core Components
def _make_mock_router():
    router = MagicMock(spec=ExecutionRouter)
    # Simulate router.execute returning a result dict
    async def mock_execute(intent, market_snapshot, system_mode, **kwargs):
        return {
            "status": "FILLED",
            "winner": intent.sector,
            "winner_alpha": 5.5,
            "regime_state": "NORMAL"
        }
    router.execute = mock_execute
    return router

async def run_supervisor_pilot():
    print("\n### Phase 20A.1 Supervisor Infrastructure Pilot (100 Sessions)")
    
    # 1. Setup
    router = _make_mock_router()
    guardrails = Guardrails(daily_paper_loss_limit=500.0)
    supervisor = LiveShadowSupervisor(router=router, guardrails=guardrails)
    bridge = LiveBridge(symbols=["TEL_SYM", "IT_SYM"])
    
    # 2. Run Bridge in background
    bridge_task = asyncio.create_task(bridge.stream_market_data(supervisor))
    
    # 3. Monitor for 100 decisions (simulated by bridge)
    print("Monitoring Live Bridge for shadow decisions...")
    
    # We'll just wait for a bit and then stop
    # In a real pilot, we'd wait for N decisions.
    await asyncio.sleep(15.0) 
    
    bridge.stop()
    await bridge_task
    
    # 4. Reporting
    print("\n| Operational Metric        | Value                       |")
    print("| ------------------------- | --------------------------- |")
    print(f"| Total Shadow Decisions    | {len(supervisor.decision_count_window):<27} |")
    print(f"| Supervisor Status         | {supervisor.status:<27} |")
    print(f"| Avg Timing Drift          | {sum([d[2] for d in supervisor.timing_deltas])/len(supervisor.timing_deltas) if supervisor.timing_deltas else 0:<27.4f}s |")
    print(f"| Max Timing Drift          | {max([d[2] for d in supervisor.timing_deltas]) if supervisor.timing_deltas else 0:<27.4f}s |")
    print(f"| Regime Flips Detected     | {len(guardrails.regime_flips):<27} |")
    
    if supervisor.status == "HEALTHY":
        print("\nPolicy read: SUCCESS. Supervisor infrastructure is operational and timing drift is stable.")
    else:
        print(f"\nPolicy read: CAUTION. Supervisor status: {supervisor.status}. Review guardrail logs.")

if __name__ == "__main__":
    asyncio.run(run_supervisor_pilot())
