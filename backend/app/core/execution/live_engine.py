import time
from typing import Dict, Any
from backend.app.models.execution import TradeIntent
from backend.app.adapters.zerodha.client import ZerodhaClient

class LiveExecutionEngine:
    def __init__(self, broker_client: ZerodhaClient):
        self.broker = broker_client

    def execute_intent(self, intent: TradeIntent, market_snapshot: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes an approved and pre-validated intent.
        Order Strategy: LIMIT with price protection, fallback to MARKET if unfilled.
        """
        send_time = time.time()
        
        current_price = market_snapshot.get("ask" if intent.action == "BUY" else "bid", intent.decision_price)
        
        # Order Strategy: Add 0.1% protection to current price for the LIMIT order
        protection_buffer = current_price * 0.001
        limit_price = current_price + protection_buffer if intent.action == "BUY" else current_price - protection_buffer
        
        # 1. Dispatch LIMIT Order to Broker
        result = self.broker.place_order(
            client_order_id=intent.client_order_id,
            symbol=intent.symbol,
            qty=intent.qty,
            transaction_type=intent.action,
            order_type="LIMIT",
            price=round(limit_price, 2)
        )
        
        ack_time = time.time()
        
        if result["status"] == "SUCCESS":
            return {
                "intent_id": intent.intent_id,
                "broker_order_id": result["broker_order_id"],
                "status": "ORDER_OPEN",
                "latency_ms": {
                    "broker_send_ms": (ack_time - send_time) * 1000
                }
            }
        else:
            return {
                "intent_id": intent.intent_id,
                "status": "EXECUTION_FAILED",
                "reason": result.get("reason", "UNKNOWN_BROKER_ERROR")
            }
