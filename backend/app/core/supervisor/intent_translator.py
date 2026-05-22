"""
Phase 20D.2 — GEO Intent Translator
Converts standard feed ticks into shadow intents for the Supervisor.
Applies deduplication, sector mapping, and eligibility gates.
"""
import time
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class IntentTranslator:
    """
    Translates live market ticks into Supervisor-compatible shadow intents.
    
    Rules:
    - Max 1 intent per symbol per dedup_window_s (default: 5s)
    - Ignores ticks from UNKNOWN sectors
    - Ignores ticks with ingest_latency > stale_threshold_ms
    - Tags each intent with its originating tick_id for lineage
    """

    def __init__(self, dedup_window_s: float = 5.0, stale_threshold_ms: float = 3000.0):
        self.dedup_window_s = dedup_window_s
        self.stale_threshold_ms = stale_threshold_ms
        self._last_intent_ts: Dict[str, float] = {}  # symbol → last intent timestamp
        self._dedup_count = 0
        self._stale_drop_count = 0
        self._translated_count = 0

    def from_tick(self, tick: Dict[str, Any]) -> Optional[Any]:
        """
        Convert a standard tick dict into a MockIntent, or return None if gated.
        """
        symbol = tick.get("symbol")
        sector = tick.get("sector")
        tick_id = tick.get("tick_id")
        ingest_latency = tick.get("ingest_latency_ms", 0.0)

        # Gate 1: Unknown sector — no intent
        if sector == "UNKNOWN" or not sector:
            return None

        # Gate 2: Stale tick — drop silently
        if ingest_latency > self.stale_threshold_ms:
            self._stale_drop_count += 1
            logger.debug(f"INTENT_TRANSLATOR: Dropped stale tick {symbol} ({ingest_latency:.0f}ms)")
            return None

        # Gate 3: Deduplication window
        now = time.monotonic()
        last = self._last_intent_ts.get(symbol, 0.0)
        if (now - last) < self.dedup_window_s:
            self._dedup_count += 1
            return None

        # Emit intent
        self._last_intent_ts[symbol] = now
        self._translated_count += 1

        # Build MockIntent compatible with LiveShadowSupervisor.process_intent()
        intent = type("FeedIntent", (), {
            "symbol": symbol,
            "sector": sector,
            "ltp": tick.get("ltp"),
            "intent_id": tick_id,  # Use tick_id as intent lineage anchor
            "source": tick.get("source", "unknown"),
        })
        return intent

    def telemetry(self) -> Dict[str, Any]:
        return {
            "translated": self._translated_count,
            "dedup_dropped": self._dedup_count,
            "stale_dropped": self._stale_drop_count,
            "dedup_window_s": self.dedup_window_s,
            "stale_threshold_ms": self.stale_threshold_ms,
        }
