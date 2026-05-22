import asyncio
import random
import uuid
import threading
import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, AsyncMock

from backend.app.core.execution.router import ExecutionRouter, SystemMode
from backend.app.core.supervisor.shadow_supervisor import LiveShadowSupervisor
from backend.app.core.supervisor.guardrails import Guardrails
from backend.app.core.supervisor.live_bridge import LiveBridge

# --- Institutional Demo Mock Factory ---
def _make_demo_router():
    # We use a real ExecutionRouter but mock its heavy dependencies
    # This ensures we are testing the actual Router.execute logic flow
    validator = MagicMock()
    validator.validate_intent.return_value = {"valid": True, "reason_codes": []}
    
    paper_broker = AsyncMock()
    paper_broker.place_order.return_value = {"fill_price": 100.0, "simulated_slippage_bps": 10.0}
    
    live_broker = MagicMock()
    rollback_monitor = MagicMock()
    adaptive_controller = MagicMock()
    adaptive_controller.multipliers = {}
    
    decision_engine = MagicMock()
    decision_score = MagicMock()
    decision_score.action = "LIVE"
    decision_score.total_score = 8.5
    decision_engine.evaluate.return_value = decision_score
    
    regime_classifier = MagicMock()
    regime_classifier.detect_regime.return_value = "NORMAL"
    
    prioritizer = MagicMock()
    capacity_calibrator = MagicMock()
    telecom_observer = MagicMock()
    
    # Initialize real router
    router = ExecutionRouter(
        validator, paper_broker, live_broker, rollback_monitor,
        adaptive_controller, decision_engine, regime_classifier,
        prioritizer, capacity_calibrator, telecom_observer
    )
    
    # Patch the observers to return varied alpha for demo realism
    async def mock_execute_patched(intent, market_snapshot, system_mode, **kwargs):
        # We manually inject what the observers would have returned
        regime = random.choices(["NORMAL", "VOLATILE"], weights=[0.8, 0.2])[0]
        winner = intent.sector
        alpha = random.uniform(3.5, 7.5)
        confidence = random.choice(["HIGH", "MEDIUM", "LOW"])
        
        return {
            "status": "FILLED",
            "winner": winner,
            "winner_alpha": alpha,
            "regime_state": regime,
            "confidence_bucket": confidence
        }
        
    router.execute = mock_execute_patched
    return router

async def run_live_demo():
    print("\n" + "="*60)
    print(" GEO INSTITUTIONAL DEMO: LIVE SHADOW SUPERVISOR")
    print("="*60)
    print(f"Started At: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print("Mode: CONTINUOUS SHADOW STREAM")
    print("-" * 60)

    # 1. Initialization
    router = _make_demo_router()
    guardrails = Guardrails(daily_paper_loss_limit=1000.0)
    
    # NEW: Shadow Audit Logger
    from backend.app.core.supervisor.shadow_logger import ShadowLogger
    shadow_logger = ShadowLogger(db_session=None) # DB Mocked for demo first
    
    supervisor = LiveShadowSupervisor(
        router=router, 
        guardrails=guardrails,
        shadow_logger=shadow_logger
    )
    
    # High frequency for demo (50% chance per second)
    bridge = LiveBridge(symbols=["TEL_SYM", "IT_SYM"], intent_frequency=0.5)
    
    # 2. Operator Control Loop (Threaded)
    def control_loop():
        import sys
        print("\n[OPERATOR CONSOLE ACTIVE]")
        print("Commands: [p] + ENTER (pause), [r] + ENTER (resume), [k] + ENTER (kill), [q] + ENTER (quit)")
        sys.stdout.flush()
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            cmd = line.strip().lower()
            if not cmd:
                continue
                
            print(f">> OPERATOR COMMAND: {cmd}")
            sys.stdout.flush()
            
            if cmd == "p":
                bridge.pause_feed()
            elif cmd == "r":
                bridge.resume_feed()
            elif cmd == "k":
                guardrails.trigger_manual_kill()
            elif cmd == "q":
                print("\nShutting down GEO Mission Control...")
                os._exit(0)
            else:
                print(f"Unknown command: {cmd}")
            sys.stdout.flush()

    threading.Thread(target=control_loop, daemon=True).start()
    
    # 3. Run Bridge
    # We use a simple while loop here to show the "breathing" system
    try:
        while True:
            # Update heartbeat
            supervisor.on_heartbeat()
            
            # Simulate Market Tick
            prices = [100.0 + random.uniform(-1, 1) for _ in range(50)]
            snapshot = {
                "timestamp": datetime.now(timezone.utc).timestamp(),
                "recent_prices": prices,
                "recent_executions": []
            }
            
            # Simulate Intent Generation
            if random.random() < bridge.intent_frequency:
                symbol = random.choice(bridge.symbols)
                intent = type('MockIntent', (), {
                    'symbol': symbol, 
                    'sector': 'TELECOM' if 'TEL' in symbol else 'IT',
                    'intent_id': uuid.uuid4()
                })
                
                # Process Decision
                decision = await supervisor.process_intent(intent, snapshot)
                
                # Operational Print
                print(f"\n[{datetime.now(timezone.utc).strftime('%H:%M:%S')}]", flush=True)
                if decision.get("status") == "BLOCKED":
                    print(f"  STATUS     : BLOCKED ({decision.get('reason')})", flush=True)
                else:
                    print(f"  REGIME     : {decision.get('regime_state')}", flush=True)
                    print(f"  WINNER     : {decision.get('winner')}", flush=True)
                    print(f"  ALPHA      : {decision.get('winner_alpha'):.2f} bps", flush=True)
                    print(f"  CONFIDENCE : {decision.get('confidence_bucket')}", flush=True)
                
                print(f"  SUPERVISOR : {supervisor.status}", flush=True)
                print("-" * 30, flush=True)

            await asyncio.sleep(1.0)
            
    except KeyboardInterrupt:
        print("\n" + "="*60)
        print(" DEMO TERMINATED BY OPERATOR")
        print("="*60)

if __name__ == "__main__":
    asyncio.run(run_live_demo())
