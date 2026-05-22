import time
import uuid
from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Optional, Set

@dataclass(frozen=True)
class JournalEntry:
    entry_id: str
    timestamp: float
    event_type: str  # SUBMIT_REQUEST / BROKER_CALLBACK / STATE_TRANSITION / RECONCILIATION
    payload: dict

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "JournalEntry":
        return cls(**data)

class ExecutionJournal:
    """
    Authoritative, thread-safe (conceptually in-memory) append-only execution log.
    Ensures absolute deduplication for idempotency_keys and exchange_execution_ids.
    """
    def __init__(self):
        self.entries: List[JournalEntry] = []
        self.seen_idempotency_keys: Set[str] = set()
        self.seen_execution_ids: Set[str] = set()

    def write_entry(self, event_type: str, payload: dict) -> JournalEntry:
        """
        Appends an entry to the journal.
        Enforces deduplication for intent key and exchange execution IDs.
        """
        # Deduplication checks
        if event_type == "SUBMIT_REQUEST":
            ik = payload.get("idempotency_key")
            if ik:
                if self.is_duplicate_intent_key(ik):
                    raise ValueError(f"Duplicate OrderIntent idempotency key: {ik}")
                self.seen_idempotency_keys.add(ik)
        elif event_type == "BROKER_CALLBACK":
            ee_id = payload.get("exchange_execution_id")
            if ee_id:
                if self.is_duplicate_execution_id(ee_id):
                    raise ValueError(f"Duplicate ExecutionReport exchange execution ID: {ee_id}")
                self.seen_execution_ids.add(ee_id)

        entry = JournalEntry(
            entry_id=f"JE_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            event_type=event_type,
            payload=payload
        )
        self.entries.append(entry)
        return entry

    def is_duplicate_execution_id(self, exchange_execution_id: str) -> bool:
        """Check if this exchange execution ID has already been logged."""
        if not exchange_execution_id:
            return False
        return exchange_execution_id in self.seen_execution_ids

    def is_duplicate_intent_key(self, idempotency_key: str) -> bool:
        """Check if this idempotency key has already been logged."""
        if not idempotency_key:
            return False
        return idempotency_key in self.seen_idempotency_keys

    def get_entries_by_type(self, event_type: str) -> List[JournalEntry]:
        """Filter journal entries by event type."""
        return [e for e in self.entries if e.event_type == event_type]
