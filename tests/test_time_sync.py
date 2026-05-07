import pytest
from datetime import datetime, timezone, timedelta
from backend.app.core.data.time_sync import TimeSync

def test_old_data_rejection():
    # 65 seconds old
    now = datetime.now(timezone.utc)
    old_time = now - timedelta(seconds=65)
    
    status, should_process = TimeSync.validate_timestamp("TCS", old_time, system_time=now)
    assert status == "TOO_OLD"
    assert should_process is False

def test_late_data_idempotent():
    now = datetime.now(timezone.utc)
    late_time = now - timedelta(seconds=3)
    
    # First process should warn but pass
    status1, should_process1 = TimeSync.validate_timestamp("INFY", late_time, system_time=now)
    assert status1 == "WARN"
    assert should_process1 is True
    
    # Second process of exact same tick should be rejected
    status2, should_process2 = TimeSync.validate_timestamp("INFY", late_time, system_time=now)
    assert status2 == "ALREADY_PROCESSED"
    assert should_process2 is False
