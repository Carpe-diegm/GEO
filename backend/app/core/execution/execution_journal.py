"""
execution_journal.py — Phase 25 / Phase 26 integration

Phase 26 upgrade: ExecutionJournal now operates as a thin façade over
the durable EventStore. Every write_entry() call translates to a
canonical EventEnvelope persisted in the SQLite event store.

The in-memory fallback (entries list) is preserved for backward
compatibility with tests that don't inject an EventStore.

Journal ↔ EventStore event type mapping:
  SUBMIT_REQUEST     → OrderIntentSubmitted     (DOMAIN)
  BROKER_CALLBACK    → ExecutionReportReceived  (INTEGRATION)
  STATE_TRANSITION   → StateTransitionRecorded  (DOMAIN)
  RECONCILIATION     → ReconciliationCompleted  (DOMAIN)
"""

import time
import uuid
from dataclasses import dataclass, asdict
from typing import List, Optional, Set

from backend.app.core.execution.event_store import (
    EventStore,
    build_event,
    AGGREGATE_TYPE_EXECUTION,
    EVENT_CATEGORY_DOMAIN,
    EVENT_CATEGORY_INTEGRATION,
    EVENT_CATEGORY_SYSTEM,
)

# ---------------------------------------------------------------------------
# Journal ↔ EventStore category / type mappings
# ---------------------------------------------------------------------------

_JOURNAL_TO_EVENT_TYPE = {
    "SUBMIT_REQUEST":  ("OrderIntentSubmitted",    EVENT_CATEGORY_DOMAIN),
    "BROKER_CALLBACK": ("ExecutionReportReceived", EVENT_CATEGORY_INTEGRATION),
    "STATE_TRANSITION":("StateTransitionRecorded", EVENT_CATEGORY_DOMAIN),
    "RECONCILIATION":  ("ReconciliationCompleted", EVENT_CATEGORY_DOMAIN),
}

_DEFAULT_EVENT = ("JournalEntry", EVENT_CATEGORY_SYSTEM)


# ---------------------------------------------------------------------------
# JournalEntry — lightweight in-memory record (unchanged API)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# ExecutionJournal — Phase 26 durable façade
# ---------------------------------------------------------------------------

class ExecutionJournal:
    """
    Append-only execution journal.

    Phase 26: Optionally backed by a durable EventStore.
    When event_store + aggregate_id are provided, every write_entry()
    persists a canonical EventEnvelope to SQLite before returning.

    Phase 25 compatibility: without event_store injection, behaviour is
    identical to the original in-memory journal.
    """

    def __init__(
        self,
        event_store: Optional[EventStore] = None,
        aggregate_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ):
        self.event_store = event_store
        self.aggregate_id = aggregate_id
        self.correlation_id = correlation_id or str(uuid.uuid4())

        # In-memory fallback / cache
        self.entries: List[JournalEntry] = []
        self.seen_idempotency_keys: Set[str] = set()
        self.seen_execution_ids: Set[str] = set()

    # ------------------------------------------------------------------
    # Core write path
    # ------------------------------------------------------------------

    def write_entry(self, event_type: str, payload: dict) -> JournalEntry:
        """
        Appends an entry to the journal.

        Enforces deduplication for idempotency_key and exchange_execution_id.
        If backed by an EventStore, persists as a canonical EventEnvelope.
        """
        # --- Deduplication checks (in-memory layer) ---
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

        # --- Build in-memory JournalEntry ---
        entry = JournalEntry(
            entry_id=f"JE_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            event_type=event_type,
            payload=payload,
        )
        self.entries.append(entry)

        # --- Persist to EventStore if available ---
        if self.event_store and self.aggregate_id:
            self._persist_to_store(event_type, payload, entry)

        return entry

    def _persist_to_store(self, event_type: str, payload: dict, entry: JournalEntry) -> None:
        """Translates a journal write into a persistent EventEnvelope."""
        mapped_type, category = _JOURNAL_TO_EVENT_TYPE.get(event_type, _DEFAULT_EVENT)

        next_version = self.event_store.get_latest_version(self.aggregate_id) + 1
        prev_hash = self.event_store.get_latest_event_hash(self.aggregate_id)

        idempotency_key = (
            payload.get("idempotency_key") or
            payload.get("exchange_execution_id") or
            entry.entry_id
        )

        envelope = build_event(
            event_type=mapped_type,
            event_category=category,
            aggregate_type=AGGREGATE_TYPE_EXECUTION,
            aggregate_id=self.aggregate_id,
            event_version=next_version,
            payload=payload,
            previous_event_hash=prev_hash,
            correlation_id=self.correlation_id,
            causation_id=entry.entry_id,
            schema_version="journal_v1",
            idempotency_key=idempotency_key,
        )
        self.event_store.save_events(self.aggregate_id, [envelope])

    # ------------------------------------------------------------------
    # Deduplication helpers (unchanged API)
    # ------------------------------------------------------------------

    def is_duplicate_execution_id(self, exchange_execution_id: str) -> bool:
        if not exchange_execution_id:
            return False
        return exchange_execution_id in self.seen_execution_ids

    def is_duplicate_intent_key(self, idempotency_key: str) -> bool:
        if not idempotency_key:
            return False
        return idempotency_key in self.seen_idempotency_keys

    def get_entries_by_type(self, event_type: str) -> List[JournalEntry]:
        return [e for e in self.entries if e.event_type == event_type]
