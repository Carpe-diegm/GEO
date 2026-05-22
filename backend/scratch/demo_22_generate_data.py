import asyncio
import time
import random
from backend.app.core.supervisor.shadow_supervisor import LiveShadowSupervisor
from backend.app.core.supervisor.approval_queue import ApprovalQueue
from backend.app.core.supervisor.live_feed_adapter import MockFeedAdapter
from backend.app.core.supervisor.intent_translator import IntentTranslator
from backend.app.core.supervisor.shadow_logger import ShadowLogger
from backend.app.core.supervisor.guardrails import Guardrails
from backend.scratch.demo_20e_human_approval import _make_demo_router
import logging

logging.basicConfig(level=logging.WARNING)

async def auto_operator(queue: ApprovalQueue, logger: ShadowLogger):
    print("Auto-operator started.")
    while True:
        # We peek at _pending
        if getattr(queue, '_pending', None):
            await asyncio.sleep(random.uniform(0.1, 0.4)) # Simulate decision time
            
            if random.random() < 0.2:
                decision = await queue.resolve("HUMAN_REJECTED")
            elif random.random() < 0.2:
                # 20% chance to adjust weight down by half
                current_weight = queue._pending.result.get("allocation_plan", {}).get("proposed_weight_pct", 0.1)
                decision = await queue.resolve("HUMAN_ADJUSTED", adjusted_weight_pct=current_weight/2.0)
            else:
                decision = await queue.resolve("HUMAN_APPROVED")
                
            if decision:
                # IMPORTANT: Actually persist the human decision to the DB using the same logger
                logger.persist(decision.result)
        else:
            await asyncio.sleep(0.05)

async def run_data_gen():
    router = _make_demo_router() # Now this creates and sets portfolio_manager
    queue = ApprovalQueue(max_size=1, timeout_s=1.0, portfolio_manager=router.portfolio_manager)
    logger = ShadowLogger(db_session=None)
    guardrails = Guardrails(daily_paper_loss_limit=1000.0)
    
    supervisor = LiveShadowSupervisor(
        router=router,
        guardrails=guardrails,
        shadow_logger=logger, 
        approval_queue=queue
    )
    supervisor.check_rate_limit = lambda: True
    
    # Run 1: v1.0
    print("Generating Policy v1.0 Data...")
    
    op_task = asyncio.create_task(auto_operator(queue, logger))
    
    def generate_for_policy(version, dedup, suppression_rate, count):
        translator = IntentTranslator(dedup_window_s=dedup, stale_threshold_ms=10000.0)
        feed = MockFeedAdapter(
            symbols=["TEL_SYM", "IT_SYM", "BHARTIARTL", "TCS"],
            tick_interval_s=0.1,
            simulate_staleness=False, 
        )
        
        async def run_feed():
            intents_generated = 0
            async for tick in feed.stream():
                if intents_generated >= count:
                    break
                
                # Mock high suppression for v1.1
                if random.random() < suppression_rate:
                    # Simulate translator dropping
                    continue

                from datetime import datetime, timezone
                supervisor.last_heartbeat = datetime.now(timezone.utc)
                supervisor._decisions_this_minute = 0
                intent = translator.from_tick(tick)
                if intent is None:
                    continue
                
                market_snapshot = {
                    "timestamp": tick["timestamp"],
                    "recent_executions": [],
                    "tick_id": tick["tick_id"],
                    "ingest_latency_ms": tick["ingest_latency_ms"],
                    "policy_metadata": {
                        "allocator": {"version": version, "phase": "alpha"},
                        "supervisor": {"loss_limit": 1000.0, "dedup_s": dedup},
                        "governance": {"timeout_s": 10.0, "max_queue": 1}
                    }
                }
                
                result = await supervisor.process_intent(intent, market_snapshot)
                
                if result.get("status") == "PENDING_APPROVAL":
                    # Override the policy version in the pending decision result
                    queue._pending.result["policy_version"] = version
                    intents_generated += 1
                
        return run_feed()

    await generate_for_policy("v1.0", 3.0, 0.1, 30)
    await asyncio.sleep(1.0) # Let queue drain
    
    print("Generating Policy v1.1 Data...")
    await generate_for_policy("v1.1", 1.0, 0.5, 30)
    await asyncio.sleep(1.0) # Let queue drain
    
    op_task.cancel()
    print("Data generation complete.")

if __name__ == "__main__":
    asyncio.run(run_data_gen())
