from datetime import datetime
from typing import Dict, Any

MIN_REQUIRED_CANDLES = 50
MIN_REQUIRED_FOR_ATR = 14

class DataValidator:
    @staticmethod
    def validate_ohlcv(data: Dict[str, Any]) -> bool:
        try:
            if not data.get("timestamp"):
                return False
                
            open_p = float(data["open"])
            high_p = float(data["high"])
            low_p = float(data["low"])
            close_p = float(data["close"])
            volume = float(data["volume"])

            if any(p < 0 for p in [open_p, high_p, low_p, close_p, volume]):
                return False

            if high_p < open_p or high_p < close_p or high_p < low_p:
                return False

            if low_p > open_p or low_p > close_p:
                return False

            return True
        except (KeyError, ValueError, TypeError):
            return False

    @staticmethod
    def check_data_sufficiency(candle_count: int) -> Dict[str, Any]:
        """
        Data Sufficiency Guard
        """
        if candle_count < MIN_REQUIRED_CANDLES:
            return {
                "sufficient": False,
                "reason": f"INSUFFICIENT_DATA: {candle_count} < {MIN_REQUIRED_CANDLES}"
            }
        return {"sufficient": True}

    @staticmethod
    def calculate_freshness(timestamp: datetime, now: datetime = None) -> int:
        if now is None:
            now = datetime.utcnow()
        delta = now - timestamp
        return int(delta.total_seconds() * 1000)
