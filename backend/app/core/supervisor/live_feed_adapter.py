"""
Phase 20D.1 — GEO Live Feed Adapter
Provides a standard tick format across all feed sources.
Zero execution authority. Read-only, shadow-only.
"""
import asyncio
import random
import time
import uuid
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import AsyncGenerator, Dict, Any, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Standard Tick Format
# All adapters MUST produce ticks in this schema.
# ---------------------------------------------------------------------------
# {
#   "tick_id":           str   — unique per tick
#   "symbol":            str
#   "sector":            str   — TELECOM | IT | BANKING | UNKNOWN
#   "ltp":               float — last traded price
#   "volume":            int
#   "timestamp":         float — UTC epoch (market event time)
#   "ingest_latency_ms": float — transport delay in ms
#   "source":            str   — mock | zerodha | polygon | csv
# }
# ---------------------------------------------------------------------------

SYMBOL_SECTOR_MAP = {
    "TEL_SYM":   "TELECOM",
    "RCOM":      "TELECOM",
    "IDEA":      "TELECOM",
    "BHARTIARTL":"TELECOM",
    "IT_SYM":    "IT",
    "TCS":       "IT",
    "INFY":      "IT",
    "WIPRO":     "IT",
    "HCLTECH":   "IT",
    "ICICIBANK": "BANKING",
    "HDFCBANK":  "BANKING",
    "SBIN":      "BANKING",
}

def resolve_sector(symbol: str) -> str:
    return SYMBOL_SECTOR_MAP.get(symbol, "UNKNOWN")


class BaseFeedAdapter(ABC):
    """
    Abstract read-only market feed adapter.
    All concrete adapters must implement stream().
    """
    source: str = "base"

    def __init__(self, symbols: list):
        self.symbols = symbols
        self.is_active = False
        self._reconnect_count = 0
        self._stale_tick_count = 0

    @abstractmethod
    async def stream(self) -> AsyncGenerator[Dict[str, Any], None]:
        """Yields standard tick dicts indefinitely."""
        pass

    def stop(self):
        self.is_active = False
        logger.info(f"FEED_ADAPTER [{self.source}]: Stopped.")

    def _make_tick(self, symbol: str, ltp: float, volume: int,
                   market_ts: Optional[float] = None) -> Dict[str, Any]:
        """Build a standard tick dict with ingest latency."""
        now = datetime.now(timezone.utc).timestamp()
        market_ts = market_ts or now
        return {
            "tick_id": str(uuid.uuid4()),
            "symbol": symbol,
            "sector": resolve_sector(symbol),
            "ltp": round(ltp, 2),
            "volume": volume,
            "timestamp": market_ts,
            "ingest_latency_ms": round((now - market_ts) * 1000, 2),
            "source": self.source,
        }

    def telemetry(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "symbols": self.symbols,
            "is_active": self.is_active,
            "reconnect_count": self._reconnect_count,
            "stale_tick_count": self._stale_tick_count,
        }


class MockFeedAdapter(BaseFeedAdapter):
    """
    Simulates a realistic 1Hz market feed for local shadow testing.
    Replaces the old LiveBridge mock. Supports configurable drift simulation.
    """
    source = "mock"

    def __init__(self, symbols: list = None, tick_interval_s: float = 1.0,
                 simulate_staleness: bool = False):
        super().__init__(symbols or ["TEL_SYM", "IT_SYM"])
        self.tick_interval_s = tick_interval_s
        self.simulate_staleness = simulate_staleness
        self._base_prices = {s: 100.0 + random.uniform(-10, 10) for s in self.symbols}

    async def stream(self) -> AsyncGenerator[Dict[str, Any], None]:
        self.is_active = True
        logger.info(f"FEED_ADAPTER [mock]: Starting feed for {self.symbols}")
        while self.is_active:
            for symbol in self.symbols:
                # Simulate price walk
                self._base_prices[symbol] += random.uniform(-0.5, 0.5)
                ltp = self._base_prices[symbol]
                volume = random.randint(1000, 50000)

                # Optionally simulate a stale tick (old timestamp)
                market_ts = datetime.now(timezone.utc).timestamp()
                if self.simulate_staleness and random.random() < 0.05:
                    market_ts -= 15.0  # 15s stale
                    self._stale_tick_count += 1

                yield self._make_tick(symbol, ltp, volume, market_ts)

            await asyncio.sleep(self.tick_interval_s)


class ZerodhaFeedAdapter(BaseFeedAdapter):
    """
    Stub for Zerodha KiteConnect websocket feed.
    NOT wired for execution. Read-only tick ingestion only.
    """
    source = "zerodha"

    def __init__(self, symbols: list, api_key: str = None, access_token: str = None):
        super().__init__(symbols)
        self.api_key = api_key
        self.access_token = access_token
        logger.warning("FEED_ADAPTER [zerodha]: Stub mode — no live connection established.")

    async def stream(self) -> AsyncGenerator[Dict[str, Any], None]:
        """
        TODO: Implement KiteConnect websocket integration.
        kws = KiteTicker(api_key, access_token)
        kws.on_ticks = self._on_ticks
        kws.connect(threaded=True)
        """
        raise NotImplementedError(
            "ZerodhaFeedAdapter requires KiteConnect credentials. "
            "Use MockFeedAdapter for local shadow testing."
        )
        yield  # Make it a generator
