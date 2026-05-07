from typing import List, Dict, Any
from backend.app.core.data.validator import DataValidator

class DataCleaner:
    @staticmethod
    def process_raw_batch(raw_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Removes duplicates, validates, and prepares for ohlcv_clean.
        """
        clean_records = []
        seen_timestamps = set()

        for record in raw_records:
            # Deduplicate by timestamp and symbol
            key = (record.get("symbol"), record.get("timestamp"))
            if key in seen_timestamps:
                continue
            seen_timestamps.add(key)

            is_valid = DataValidator.validate_ohlcv(record)
            
            clean_record = {
                "symbol": record["symbol"],
                "timestamp": record["timestamp"],
                "open": record["open"],
                "high": record["high"],
                "low": record["low"],
                "close": record["close"],
                "volume": record["volume"],
                "timeframe": record.get("timeframe", "1m"),
                "validated": is_valid,
                "source_latency_ms": DataValidator.calculate_freshness(record["timestamp"]) if "timestamp" in record else 0
            }
            clean_records.append(clean_record)

        return clean_records
