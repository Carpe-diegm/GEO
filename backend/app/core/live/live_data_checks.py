from datetime import datetime, timezone
from typing import Dict, Any

class LiveDataValidator:
    @staticmethod
    def validate_feed_health(feed_timestamp: datetime, current_time: datetime = None) -> Dict[str, Any]:
        if current_time is None:
            current_time = datetime.now(timezone.utc)
            
        delay = (current_time - feed_timestamp).total_seconds()
        
        if delay > 5.0:
            return {"status": "DATA_DELAYED", "delay_sec": delay, "force_hold": True}
            
        if delay < 0:
            return {"status": "DATA_MISMATCH", "delay_sec": delay, "force_hold": True}
            
        return {"status": "HEALTHY", "delay_sec": delay, "force_hold": False}
