from typing import Dict, Any

class OrderTracker:
    @staticmethod
    def handle_webhook_update(webhook_payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Processes real-time postbacks from Zerodha to update TradeIntent status.
        Prefer this over polling to avoid API limits.
        """
        broker_order_id = webhook_payload.get("order_id")
        status = webhook_payload.get("status") # OPEN, COMPLETE, CANCELLED, REJECTED
        filled_qty = webhook_payload.get("filled_quantity", 0)
        avg_price = webhook_payload.get("average_price", 0.0)
        
        # Determine internal status
        internal_status = "PENDING"
        if status == "COMPLETE":
            internal_status = "FILLED"
        elif status == "REJECTED" or status == "CANCELLED":
            internal_status = "FAILED"
        elif filled_qty > 0:
            internal_status = "PARTIAL"
            
        # In a real app, update TradeIntent table and create Trade record if FILLED
        return {
            "broker_order_id": broker_order_id,
            "internal_status": internal_status,
            "filled_qty": filled_qty,
            "fill_price": avg_price
        }
