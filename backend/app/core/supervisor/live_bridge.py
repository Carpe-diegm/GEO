from typing import Any
import asyncio
import random
from datetime import datetime, timezone
import logging

logger = logging.getLogger(__name__)

class LiveBridge:
    """
    Temporary adapter to simulate/wrap a live market feed.
    """
    def __init__(self, symbols: list = None, intent_frequency: float = 0.1):
        self.symbols = symbols or ["TEL_SYM", "IT_SYM"]
        self.intent_frequency = intent_frequency # 0.1 = 10% chance per tick
        self.is_active = False
        self.is_paused = False

    def pause_feed(self):
        self.is_paused = True
        logger.info("LIVE_BRIDGE: Feed PAUSED by operator")

    def resume_feed(self):
        self.is_paused = False
        logger.info("LIVE_BRIDGE: Feed RESUMED by operator")

    async def stream_market_data(self, supervisor: Any):
        """
        Simulates a continuous feed of price updates and intents.
        """
        self.is_active = True
        logger.info("LIVE_BRIDGE: Starting market feed simulation")
        
        while self.is_active:
            if self.is_paused:
                await asyncio.sleep(1.0)
                continue

            # 1. Update Heartbeat
            supervisor.on_heartbeat()
            
            # 2. Simulate Market Snapshot
            prices = [100.0 + random.uniform(-1, 1) for _ in range(50)]
            snapshot = {
                "timestamp": datetime.now(timezone.utc).timestamp(),
                "recent_prices": prices,
                "recent_executions": []
            }
            
            # 3. Simulate Incoming Intent (Occasionally)
            if random.random() < self.intent_frequency:
                symbol = random.choice(self.symbols)
                intent = type('MockIntent', (), {'symbol': symbol, 'sector': 'TELECOM' if 'TEL' in symbol else 'IT'})
                
                # Forward to Supervisor
                await supervisor.process_intent(intent, snapshot)
            
            await asyncio.sleep(1.0) # 1Hz heartbeat/tick

    def stop(self):
        self.is_active = False
        logger.info("LIVE_BRIDGE: Market feed stopped")
