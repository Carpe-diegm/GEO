from datetime import datetime, timezone
from typing import Dict, Any, Tuple

MAX_ACCEPTABLE_DELAY_SECONDS = 60
_processed_timestamps = set()

class TimeSync:
    @staticmethod
    def normalize_to_utc(dt: datetime) -> datetime:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    @staticmethod
    def validate_timestamp(symbol: str, timestamp: datetime, system_time: datetime = None) -> Tuple[str, bool]:
        """
        Returns (status, should_process)
        status: OK, WARN, CRITICAL, TOO_OLD
        """
        if system_time is None:
            system_time = datetime.now(timezone.utc)
        
        timestamp = TimeSync.normalize_to_utc(timestamp)
        
        # Idempotent Check
        cache_key = f"{symbol}_{timestamp.isoformat()}"
        if cache_key in _processed_timestamps:
            return ("ALREADY_PROCESSED", False)

        drift = (system_time - timestamp).total_seconds()
        
        if drift < 0:
            # Future timestamp
            return ("CRITICAL", False)
        
        if drift > MAX_ACCEPTABLE_DELAY_SECONDS:
            return ("TOO_OLD", False)
            
        _processed_timestamps.add(cache_key)

        if drift <= 2.0:
            return ("OK", True)
        elif drift <= 5.0:
            return ("WARN", True)
        else:
            return ("CRITICAL", True)

    @staticmethod
    def mark_processed(symbol: str, timestamp: datetime):
        timestamp = TimeSync.normalize_to_utc(timestamp)
        _processed_timestamps.add(f"{symbol}_{timestamp.isoformat()}")
