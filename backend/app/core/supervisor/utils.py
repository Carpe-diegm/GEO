import time
import uuid

def generate_proposal_id() -> str:
    """
    Generates a time-sortable ID similar to ULID/UUIDv7.
    Format: <13-digit-ms-timestamp>-<12-hex-random>
    Enables chronological sorting without relying on DB inserts.
    """
    timestamp = int(time.time() * 1000)
    random_part = uuid.uuid4().hex[:12]
    return f"{timestamp:013d}-{random_part}"
