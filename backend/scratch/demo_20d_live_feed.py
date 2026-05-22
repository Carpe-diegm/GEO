"""
Phase 20D — GEO Live Feed Shadow Demo
Replaces demo_live_shadow.py mock intent loop with a real feed adapter pipeline.

Architecture:
    MockFeedAdapter → IntentTranslator → LiveShadowSupervisor → ShadowLogger

Zero execution authority. Shadow-only.

Usage:
    PYTHONPATH=. python3 -u backend/scratch/demo_20d_live_feed.py
"""
import asyncio
import logging
import threading
import sys
import os
from datetime import datetime, timezone

# Flush stdout for real-time terminal output
sys.stdout.reconfigure(line_buffering=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("logs/geo_20d.log"),
    ]
)
logger = logging.getLogger("demo_20d")
os.makedirs("logs", exist_ok=True)

from backend.app.core.supervisor.live_feed_adapter import MockFeedAdapter
from backend.app.core.supervisor.intent_translator import IntentTranslator
from backend.app.core.supervisor.shadow_supervisor import LiveShadowSupervisor
from backend.app.core.supervisor.shadow_logger import ShadowLogger
from backend.app.core.supervisor.guardrails import Guardrails


def _make_demo_router():
    """Import demo router from existing demo."""
    from backend.scratch.demo_live_shadow import _make_demo_router as _orig
    return _orig()


def operator_console(supervisor, feed_adapter, translator):
    """Threaded operator controls."""
    print("\n  [p] Pause   [r] Resume   [k] Kill Feed   [q] Quit\n", flush=True)
    while True:
        try:
            cmd = input().strip().lower()
        except EOFError:
            break
        if cmd == "p":
            supervisor.pause()
            print("  ⏸  Supervisor paused.", flush=True)
        elif cmd == "r":
            supervisor.resume()
            print("  ▶  Supervisor resumed.", flush=True)
        elif cmd == "k":
            feed_adapter.stop()
            print("  🔴 Feed killed.", flush=True)
        elif cmd == "q":
            feed_adapter.stop()
            supervisor.halt()
            print("  🛑 Session terminated.", flush=True)
            break
        elif cmd == "t":
            # Print live telemetry snapshot
            ft = feed_adapter.telemetry()
            tt = translator.telemetry()
            print(f"\n  Feed : {ft}", flush=True)
            print(f"  Trans: {tt}\n", flush=True)


async def run_shadow_feed():
    router = _make_demo_router()
    guardrails = Guardrails(daily_paper_loss_limit=1000.0)
    shadow_logger = ShadowLogger(db_session=None)
    supervisor = LiveShadowSupervisor(router, guardrails, shadow_logger)

    # Phase 20D.1: MockFeedAdapter (swap for ZerodhaFeedAdapter later)
    feed = MockFeedAdapter(
        symbols=["TEL_SYM", "IT_SYM", "BHARTIARTL", "TCS"],
        tick_interval_s=0.5,
        simulate_staleness=True,  # Exercise stale-tick gate
    )

    # Phase 20D.2: IntentTranslator
    translator = IntentTranslator(dedup_window_s=5.0, stale_threshold_ms=3000.0)

    print("\n" + "="*64, flush=True)
    print(f"  GEO Phase 20D — Live Feed Shadow Mode", flush=True)
    print(f"  Session : {shadow_logger.session_id}", flush=True)
    print(f"  Policy  : {shadow_logger.POLICY_VERSION}", flush=True)
    print(f"  Feed    : {feed.source} | Symbols: {feed.symbols}", flush=True)
    print(f"  Started : {datetime.now(timezone.utc).isoformat()}", flush=True)
    print("="*64 + "\n", flush=True)

    # Operator console in background thread
    t = threading.Thread(
        target=operator_console,
        args=(supervisor, feed, translator),
        daemon=True
    )
    t.start()

    # Main feed processing loop
    intent_count = 0
    async for tick in feed.stream():
        intent = translator.from_tick(tick)
        if intent is None:
            continue  # Deduped or gated

        market_snapshot = {
            "timestamp": tick["timestamp"],
            "recent_executions": [],
            "tick_id": tick["tick_id"],
            "ingest_latency_ms": tick["ingest_latency_ms"],
        }

        result = await supervisor.process_intent(intent, market_snapshot)
        intent_count += 1

        status = result.get("status", "?")
        winner = result.get("winner", "NONE")
        alpha = result.get("winner_alpha") or 0.0
        drift = result.get("timing_drift") or 0.0
        latency = tick.get("ingest_latency_ms", 0.0)

        print(
            f"[{intent_count:04d}] {tick['symbol']:<12} | "
            f"Winner: {winner:<8} | Alpha: {alpha:.2f} bps | "
            f"Status: {status:<12} | IngestLat: {latency:.1f}ms | Drift: {drift:.4f}s",
            flush=True
        )

        # Print translator stats every 20 intents
        if intent_count % 20 == 0:
            tt = translator.telemetry()
            print(f"\n  [Translator] {tt}\n", flush=True)


if __name__ == "__main__":
    asyncio.run(run_shadow_feed())
