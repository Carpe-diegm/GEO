"""
Phase 20E — GEO Human Approval Workflow Demo
Integrates the ApprovalQueue, intercepting allocator proposals for human review.

Architecture:
    Feed → Translator → Supervisor → ApprovalQueue → Operator Console → ShadowLogger

Usage:
    PYTHONPATH=. python3 -u backend/scratch/demo_20e_human_approval.py
"""
import asyncio
import logging
import threading
import sys
import os
import time
from datetime import datetime, timezone

# Flush stdout for real-time terminal output
sys.stdout.reconfigure(line_buffering=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("logs/geo_20e.log"),
    ]
)
logger = logging.getLogger("demo_20e")
os.makedirs("logs", exist_ok=True)

from backend.app.core.supervisor.live_feed_adapter import MockFeedAdapter
from backend.app.core.supervisor.intent_translator import IntentTranslator
from backend.app.core.supervisor.shadow_supervisor import LiveShadowSupervisor
from backend.app.core.supervisor.shadow_logger import ShadowLogger
from backend.app.core.supervisor.guardrails import Guardrails
from backend.app.core.supervisor.approval_queue import ApprovalQueue
from backend.app.core.portfolio.telecom_expand_observer import TelecomExpandObserver
from backend.app.core.portfolio.portfolio_manager import PortfolioManager


def _make_demo_router():
    """Import demo router from existing demo and inject PortfolioManager."""
    from backend.scratch.demo_live_shadow import _make_demo_router as _orig
    router = _orig()
    from backend.app.core.portfolio.portfolio_manager import PortfolioManager
    router.portfolio_manager = PortfolioManager(initial_capital_usd=1_000_000.0)
    return router


def operator_console(supervisor, feed_adapter, translator, queue, shadow_logger, loop):
    """Threaded operator controls handling the approval queue."""
    print("\n  [y] Approve   [a] Adjust Half   [n] Reject   [i] Ignore   [k] Kill Feed   [q] Quit\n", flush=True)
    
    # We use a non-blocking input approach or a fast poll to check for pending
    import select
    
    while True:
        # 1. Check for expired items in the background
        # We use asyncio.run_coroutine_threadsafe to interact with the async queue
        future_expire = asyncio.run_coroutine_threadsafe(queue.expire_stale(), loop)
        expired_decision = future_expire.result()
        if expired_decision:
            print(f"\n  ⏰ [TIMEOUT] Proposal expired: {expired_decision.intent.symbol}\n", flush=True)
            shadow_logger.persist(expired_decision.result)
            
        # 2. Check for pending items to prompt
        future_poll = asyncio.run_coroutine_threadsafe(queue.poll(), loop)
        pending = future_poll.result()
        
        if pending:
            symbol = pending.intent.symbol
            alloc_plan = pending.result.get("allocation_plan", {})
            proposed_weight = alloc_plan.get("proposed_weight_pct", 0.0) * 100
            proposed_capital = alloc_plan.get("proposed_capital_usd", 0.0)
            age = pending.get_age_ms() / 1000.0
            print(f"\n  🔔 [PROPOSAL] {symbol} | Weight: {proposed_weight:.1f}% (${proposed_capital:,.0f}) | Age: {age:.1f}s", flush=True)
            print("  Decision? (y/n/a/i): ", end="", flush=True)
            
            # Wait for input with a small timeout so we can re-poll expiration
            i, o, e = select.select([sys.stdin], [], [], 1.0)
            if i:
                cmd = sys.stdin.readline().strip().lower()
                if cmd == 'y':
                    res_future = asyncio.run_coroutine_threadsafe(queue.resolve("HUMAN_APPROVED"), loop)
                    resolved = res_future.result()
                    if resolved:
                        print(f"  ✅ Approved in {resolved.result.get('operator_response_time_ms', 0.0):.0f}ms\n", flush=True)
                        shadow_logger.persist(resolved.result)
                elif cmd == 'a':
                    current_weight = pending.result.get("allocation_plan", {}).get("proposed_weight_pct", 0.1)
                    res_future = asyncio.run_coroutine_threadsafe(queue.resolve("HUMAN_ADJUSTED", adjusted_weight_pct=current_weight/2.0), loop)
                    resolved = res_future.result()
                    if resolved:
                        print(f"  ⚖️ Adjusted weight down to {(current_weight/2.0)*100:.1f}%\n", flush=True)
                        shadow_logger.persist(resolved.result)
                elif cmd == 'n':
                    res_future = asyncio.run_coroutine_threadsafe(queue.resolve("HUMAN_REJECTED"), loop)
                    resolved = res_future.result()
                    if resolved:
                        print(f"  ❌ Rejected in {resolved.result.get('operator_response_time_ms', 0.0):.0f}ms\n", flush=True)
                        shadow_logger.persist(resolved.result)
                elif cmd == 'i':
                    print("  👀 Ignored. Waiting for timeout...\n", flush=True)
                elif cmd == 'q':
                    feed_adapter.stop()
                    supervisor.halt()
                    break
        else:
            # No pending items, handle normal commands
            i, o, e = select.select([sys.stdin], [], [], 0.5)
            if i:
                cmd = sys.stdin.readline().strip().lower()
                if cmd == "k":
                    feed_adapter.stop()
                    print("  🔴 Feed killed.", flush=True)
                elif cmd == "q":
                    feed_adapter.stop()
                    supervisor.halt()
                    print("  🛑 Session terminated.", flush=True)
                    break
                elif cmd == "t":
                    ft = feed_adapter.telemetry()
                    tt = translator.telemetry()
                    print(f"\n  Feed : {ft}", flush=True)
                    print(f"  Trans: {tt}\n", flush=True)


async def run_shadow_feed():
    loop = asyncio.get_running_loop()
    
    router = _make_demo_router()
    guardrails = Guardrails(daily_paper_loss_limit=1000.0)
    shadow_logger = ShadowLogger(db_session=None)
    
    # Phase 20E/23: Initialize ApprovalQueue with PortfolioManager
    approval_queue = ApprovalQueue(max_size=1, timeout_s=10.0, portfolio_manager=router.portfolio_manager)
    
    supervisor = LiveShadowSupervisor(
        router=router, 
        guardrails=guardrails, 
        shadow_logger=shadow_logger,
        approval_queue=approval_queue
    )

    feed = MockFeedAdapter(
        symbols=["TEL_SYM", "IT_SYM", "BHARTIARTL", "TCS"],
        tick_interval_s=1.0,
        simulate_staleness=False, 
    )

    # Shorter dedup window so we see more action for the demo
    translator = IntentTranslator(dedup_window_s=3.0, stale_threshold_ms=3000.0)

    print("\n" + "="*64, flush=True)
    print(f"  GEO Phase 20E — Human Approval Workflow", flush=True)
    print(f"  Session : {shadow_logger.session_id}", flush=True)
    print(f"  Timeout : {approval_queue.timeout_s}s", flush=True)
    print("="*64 + "\n", flush=True)

    # Operator console in background thread
    t = threading.Thread(
        target=operator_console,
        args=(supervisor, feed, translator, approval_queue, shadow_logger, loop),
        daemon=True
    )
    t.start()

    # Main feed processing loop
    intent_count = 0
    async for tick in feed.stream():
        intent = translator.from_tick(tick)
        if intent is None:
            continue

        # Phase 22: Inject configuration snapshot
        market_snapshot = {
            "timestamp": tick["timestamp"],
            "recent_executions": [],
            "tick_id": tick["tick_id"],
            "ingest_latency_ms": tick["ingest_latency_ms"],
            "policy_metadata": {
                "allocator": {"version": "v1.0", "phase": "alpha"},
                "supervisor": {"loss_limit": 1000.0, "dedup_s": 3.0},
                "governance": {"timeout_s": 10.0, "max_queue": 1}
            }
        }

        # This will now return PENDING_APPROVAL for FILLED decisions
        result = await supervisor.process_intent(intent, market_snapshot)
        intent_count += 1

        status = result.get("status", "?")
        
        # Don't print if it's pending, let the operator console handle it
        if status != "PENDING_APPROVAL":
            winner = result.get("winner", "NONE")
            alpha = result.get("winner_alpha") or 0.0
            print(
                f"[{intent_count:04d}] {tick['symbol']:<12} | "
                f"Status: {status:<15} | Alpha: {alpha:.2f} bps",
                flush=True
            )


if __name__ == "__main__":
    asyncio.run(run_shadow_feed())
