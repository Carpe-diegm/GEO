from typing import Dict, Any, List
from backend.app.models.execution import TradeIntent
from datetime import datetime, timezone

class ExitEngine:
    """
    Dedicated engine for Position Exit Management.
    Exit Priority: Exits bypass cooldowns and intent buffers.
    """
    def __init__(self, broker_client: Any):
        self.broker = broker_client

    def monitor_positions(self, open_positions: List[Dict[str, Any]], current_prices: Dict[str, float]) -> List[TradeIntent]:
        exit_intents = []
        
        for pos in open_positions:
            symbol = pos["symbol"]
            current_price = current_prices.get(symbol, 0.0)
            if current_price == 0.0:
                continue
                
            # Exit Logic
            hit_stop = current_price <= pos["stop_loss"]
            hit_target = current_price >= pos["target"]
            eod_close = datetime.now(timezone.utc).hour >= 10 # 3:30 PM IST = 10:00 UTC
            
            if hit_stop or hit_target or eod_close:
                # Generate an immediate, pre-approved Exit Intent
                intent = TradeIntent(
                    intent_id=f"EXIT_{symbol}_{datetime.now().timestamp()}",
                    decision_id="EXIT_ENGINE_OVERRIDE",
                    symbol=symbol,
                    action="SELL",
                    qty=pos["qty"],
                    decision_price=current_price,
                    status="APPROVED" # Bypass buffers
                )
                exit_intents.append(intent)
                
        return exit_intents
