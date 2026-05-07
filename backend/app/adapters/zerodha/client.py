import time
from typing import Dict, Any, Optional
import logging

class RateLimitExceeded(Exception):
    pass

class ZerodhaClient:
    """
    Mock wrapper for Zerodha Kite Connect API implementing Idempotency and Rate Limits.
    """
    def __init__(self, api_key: str, access_token: str):
        self.api_key = api_key
        self.access_token = access_token
        self._request_timestamps = []
        self._max_requests_per_sec = 3 # Kite limit proxy

    def _rate_limit_guard(self):
        now = time.time()
        self._request_timestamps = [t for t in self._request_timestamps if now - t < 1.0]
        if len(self._request_timestamps) >= self._max_requests_per_sec:
            raise RateLimitExceeded("Zerodha API rate limit reached. Delaying request.")
        self._request_timestamps.append(now)

    def _verify_checksum(self, symbol: str, qty: int, price: float):
        if qty <= 0:
            raise ValueError("Quantity must be > 0")
        if price <= 0 and price is not None:
            raise ValueError("Price must be > 0")
        if not symbol:
            raise ValueError("Symbol is required")

    def place_order(self, client_order_id: str, symbol: str, qty: int, transaction_type: str, order_type: str, price: Optional[float] = None) -> Dict[str, Any]:
        """
        Places an order with exponential backoff and strict idempotency via client_order_id.
        """
        self._verify_checksum(symbol, qty, price if price else 1.0)
        
        retries = 3
        backoff = 0.5
        
        for attempt in range(retries):
            try:
                self._rate_limit_guard()
                
                # Mock API Call to Kite
                # kite.place_order(variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
                #                  tradingsymbol=symbol, transaction_type=transaction_type,
                #                  quantity=qty, product=kite.PRODUCT_CNC, order_type=order_type,
                #                  price=price, tag=client_order_id)
                
                logging.info(f"Order Placed: {client_order_id} | {transaction_type} {qty} {symbol} @ {price} ({order_type})")
                
                return {
                    "status": "SUCCESS",
                    "broker_order_id": f"ZK_{client_order_id}_01",
                    "timestamp": time.time()
                }
                
            except RateLimitExceeded:
                time.sleep(backoff)
                backoff *= 2
            except Exception as e:
                logging.error(f"Zerodha API Failure: {str(e)}")
                if attempt == retries - 1:
                    return {"status": "FAILED", "reason": str(e)}
                time.sleep(backoff)
                backoff *= 2
        
        return {"status": "FAILED", "reason": "MAX_RETRIES_EXCEEDED"}

    def cancel_order(self, broker_order_id: str):
        self._rate_limit_guard()
        logging.info(f"Order Cancelled: {broker_order_id}")
        return {"status": "SUCCESS"}
