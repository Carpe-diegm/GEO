"""
event_store.py — Phase 26: Persistent Event Store

Canonical event sourcing infrastructure for GEO:
  - Deterministic serialization with ISO-8601 UTC timestamps (no floats in crypto paths)
  - SHA-256 cryptographic event hash chains
  - SQLite-backed event store with institutional SQL constraints
  - EventEnvelope contract with event categorization and stream partitioning
  - Append-only events table with stream_position global ordering
  - Snapshot table with UNIQUE (aggregate_id, version) and hash formula
  - event_outbox table with full delivery metadata
  - Stream gap detection on every append
  - upcast_event() migration hook placeholder

Event Immutability Invariant (GEO Constitution §5):
  Events are immutable once persisted.
  Corrections require compensating events. Never mutate existing rows.
"""

import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EVENT_STORE_SCHEMA_VERSION = "event_store_v1"

# Categories
EVENT_CATEGORY_DOMAIN = "DOMAIN"
EVENT_CATEGORY_INTEGRATION = "INTEGRATION"
EVENT_CATEGORY_SYSTEM = "SYSTEM"
EVENT_CATEGORY_TELEMETRY = "TELEMETRY"
EVENT_CATEGORY_GOVERNANCE = "GOVERNANCE"

# Aggregate types
AGGREGATE_TYPE_EXECUTION = "EXECUTION"
AGGREGATE_TYPE_ALLOCATION = "ALLOCATION"
AGGREGATE_TYPE_RECONCILIATION = "RECONCILIATION"
AGGREGATE_TYPE_GOVERNANCE = "GOVERNANCE"

# Sentinel hash for the genesis event (no predecessor)
GENESIS_HASH = "0" * 64

# Snapshot every N events (operational tuning parameter)
SNAPSHOT_CADENCE = 100


# ---------------------------------------------------------------------------
# Deterministic Serialization & Hashing
# ---------------------------------------------------------------------------

def canonical_serialize(payload: Any) -> str:
    """
    Deterministic JSON serializer.
    Rules:
      - sorted keys (prevents ordering nondeterminism)
      - compact separators (prevents whitespace drift)
      - ensure_ascii=False (UTF-8 stable)
      - No float timestamps in cryptographic payloads; use ISO-8601 strings.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_hash(content: str) -> str:
    """SHA-256 hex digest of a UTF-8 encoded string."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def now_utc_iso() -> str:
    """Returns the current UTC time as a canonical ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Schema Migration Hook (Upcasting)
# ---------------------------------------------------------------------------

def upcast_event(event_dict: dict) -> dict:
    """
    Forward-compatibility hook for event schema migrations.

    Old events are NEVER rewritten in the store. Historical events are
    upgraded to their current shape here during replay only.

    Example future usage:
        if event_dict.get("schema_version") == "order_intent_v1":
            event_dict["new_field"] = event_dict.get("old_field", default)

    Currently a no-op identity function. All schema_version migrations
    should be registered here as elif branches going forward.
    """
    return event_dict


# ---------------------------------------------------------------------------
# EventEnvelope — canonical institutional event wrapper
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EventEnvelope:
    """
    Canonical wrapper for all GEO system events.

    Field semantics:
      event_id            — globally unique event identifier (UUID)
      event_type          — semantic name (e.g. OrderIntentSubmitted)
      event_category      — DOMAIN | INTEGRATION | SYSTEM
      schema_version      — payload contract version key
      occurred_at         — ISO-8601 UTC string (never float for crypto safety)
      aggregate_type      — partition key (EXECUTION, ALLOCATION, etc.)
      aggregate_id        — aggregate instance identifier
      event_version       — monotonically increasing per-aggregate sequence (>0)
      causation_id        — UUID of the triggering parent event
      correlation_id      — UUID tracking the end-to-end workflow lineage
      idempotency_key     — optional deduplication key (UNIQUE enforced in DB)
      previous_event_hash — SHA-256 of the preceding event (GENESIS_HASH if first)
      event_hash          — SHA-256 of this event's canonical content + previous_hash
      payload             — JSON-serializable domain-specific event body
    """
    event_id: str
    event_type: str
    event_category: str
    schema_version: str
    occurred_at: str
    aggregate_type: str
    aggregate_id: str
    event_version: int
    causation_id: str
    correlation_id: str
    previous_event_hash: str
    event_hash: str
    payload: dict
    idempotency_key: Optional[str] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["store_schema_version"] = EVENT_STORE_SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "EventEnvelope":
        d = upcast_event(data.copy())
        d.pop("store_schema_version", None)
        return cls(**d)


def build_event(
    event_type: str,
    event_category: str,
    aggregate_type: str,
    aggregate_id: str,
    event_version: int,
    payload: dict,
    previous_event_hash: str,
    correlation_id: str,
    causation_id: str,
    schema_version: str = "v1",
    idempotency_key: Optional[str] = None,
) -> EventEnvelope:
    """
    Factory for constructing a cryptographically chained EventEnvelope.
    The event_hash is deterministically derived from all event fields + previous_hash.
    """
    event_id = str(uuid.uuid4())
    occurred_at = now_utc_iso()

    # Build the canonical content string for hashing
    # Include all identity fields to make tampering detectable
    hash_content = canonical_serialize({
        "event_id": event_id,
        "event_type": event_type,
        "event_category": event_category,
        "schema_version": schema_version,
        "occurred_at": occurred_at,
        "aggregate_type": aggregate_type,
        "aggregate_id": aggregate_id,
        "event_version": event_version,
        "causation_id": causation_id,
        "correlation_id": correlation_id,
        "idempotency_key": idempotency_key,
        "payload": payload,
    }) + previous_event_hash

    event_hash = compute_hash(hash_content)

    return EventEnvelope(
        event_id=event_id,
        event_type=event_type,
        event_category=event_category,
        schema_version=schema_version,
        occurred_at=occurred_at,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_version=event_version,
        causation_id=causation_id,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        previous_event_hash=previous_event_hash,
        event_hash=event_hash,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Snapshot:
    """
    Optimistic replay checkpoint for an aggregate stream.

    state_hash is defined as:
        SHA256(canonical_serialize(state) + last_event_hash + str(version))

    Snapshots are NEVER authoritative. Replay = snapshot state + tail events.
    """
    snapshot_id: str
    aggregate_id: str
    version: int
    last_event_hash: str
    state: dict
    state_hash: str
    created_at: str

    @staticmethod
    def compute_state_hash(state: dict, last_event_hash: str, version: int) -> str:
        content = canonical_serialize(state) + last_event_hash + str(version)
        return compute_hash(content)

    def verify_integrity(self) -> bool:
        expected = Snapshot.compute_state_hash(self.state, self.last_event_hash, self.version)
        return expected == self.state_hash

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Snapshot":
        return cls(**data)


def build_snapshot(aggregate_id: str, version: int, last_event_hash: str, state: dict) -> Snapshot:
    state_hash = Snapshot.compute_state_hash(state, last_event_hash, version)
    return Snapshot(
        snapshot_id=str(uuid.uuid4()),
        aggregate_id=aggregate_id,
        version=version,
        last_event_hash=last_event_hash,
        state=state,
        state_hash=state_hash,
        created_at=now_utc_iso(),
    )


# ---------------------------------------------------------------------------
# EventStore — SQLite-backed durable storage
# ---------------------------------------------------------------------------

class StreamVersionConflictError(Exception):
    """Raised when a non-sequential event_version is detected (stream gap)."""

class DuplicateEventError(Exception):
    """Raised when idempotency_key already exists in the events table."""


class EventStore:
    """
    Append-only, durable SQLite event store.

    SQL constraints enforced institutionally:
      events:
        stream_position  INTEGER PRIMARY KEY AUTOINCREMENT  (global total-order index)
        UNIQUE (event_id)
        UNIQUE (aggregate_id, event_version)
        UNIQUE (idempotency_key)
        CHECK (event_version > 0)
        INDEX (aggregate_id, event_version)
        INDEX (correlation_id)
        INDEX (causation_id)

      snapshots:
        UNIQUE (aggregate_id, version)
        INDEX (aggregate_id, version DESC)

      event_outbox:
        outbox_id TEXT PRIMARY KEY
        UNIQUE (event_id)
        attempt_count, last_attempt_at, dispatched_at, error_message
    """

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._create_schema()

    def _create_schema(self):
        cur = self._conn.cursor()

        # events table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS events (
                stream_position  INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id         TEXT NOT NULL UNIQUE,
                event_type       TEXT NOT NULL,
                event_category   TEXT NOT NULL,
                schema_version   TEXT NOT NULL,
                occurred_at      TEXT NOT NULL,
                aggregate_type   TEXT NOT NULL,
                aggregate_id     TEXT NOT NULL,
                event_version    INTEGER NOT NULL CHECK (event_version > 0),
                causation_id     TEXT NOT NULL,
                correlation_id   TEXT NOT NULL,
                idempotency_key  TEXT UNIQUE,
                previous_event_hash TEXT NOT NULL,
                event_hash       TEXT NOT NULL,
                payload          TEXT NOT NULL,
                UNIQUE (aggregate_id, event_version)
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_events_agg_ver ON events (aggregate_id, event_version)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_events_correlation ON events (correlation_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_events_causation ON events (causation_id)")

        # snapshots table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS snapshots (
                snapshot_id      TEXT NOT NULL,
                aggregate_id     TEXT NOT NULL,
                version          INTEGER NOT NULL,
                last_event_hash  TEXT NOT NULL,
                state            TEXT NOT NULL,
                state_hash       TEXT NOT NULL,
                created_at       TEXT NOT NULL,
                UNIQUE (aggregate_id, version)
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_agg_ver ON snapshots (aggregate_id, version DESC)")

        # event_outbox table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS event_outbox (
                outbox_id        TEXT PRIMARY KEY,
                event_id         TEXT NOT NULL UNIQUE,
                aggregate_id     TEXT NOT NULL,
                serialized_event TEXT NOT NULL,
                dispatched       INTEGER NOT NULL DEFAULT 0,
                attempt_count    INTEGER NOT NULL DEFAULT 0,
                last_attempt_at  TEXT NULL,
                dispatched_at    TEXT NULL,
                error_message    TEXT NULL
            )
        """)

        self._conn.commit()

    # ------------------------------------------------------------------
    # Event persistence
    # ------------------------------------------------------------------

    def get_latest_version(self, aggregate_id: str) -> int:
        """Returns the highest event_version for a given aggregate, or 0 if none."""
        cur = self._conn.cursor()
        cur.execute(
            "SELECT MAX(event_version) FROM events WHERE aggregate_id = ?",
            (aggregate_id,)
        )
        row = cur.fetchone()
        return row[0] if row[0] is not None else 0

    def get_latest_event_hash(self, aggregate_id: str) -> str:
        """Returns the event_hash of the most recent event, or GENESIS_HASH if none."""
        cur = self._conn.cursor()
        cur.execute(
            "SELECT event_hash FROM events WHERE aggregate_id = ? ORDER BY event_version DESC LIMIT 1",
            (aggregate_id,)
        )
        row = cur.fetchone()
        return row[0] if row else GENESIS_HASH

    def save_events(self, aggregate_id: str, events: List[EventEnvelope]):
        """
        Appends events transactionally with full concurrency safety.

        Atomicity invariant (GEO Constitution §6):
            read latest_version
            → validate sequential event_version (gap detection)
            → validate hash chain continuity
            → INSERT events rows
            → INSERT outbox rows
            → COMMIT

        All steps execute inside a single BEGIN IMMEDIATE transaction.
        No concurrent writer can interleave between the read and the write.
        StreamVersionConflictError or DuplicateEventError rolls back the
        entire batch — no partial writes ever reach the store.
        """
        if not events:
            return

        # BEGIN IMMEDIATE acquires a write lock before any reads in this block.
        # This is stronger than DEFERRED (the SQLite default) and eliminates the
        # read-then-write race window that exists when get_latest_version() is
        # called prior to the transaction.
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.cursor()

            # Read latest version and hash INSIDE the transaction boundary
            cur.execute(
                "SELECT MAX(event_version) FROM events WHERE aggregate_id = ?",
                (aggregate_id,)
            )
            row = cur.fetchone()
            current_version = row[0] if row[0] is not None else 0

            cur.execute(
                "SELECT event_hash FROM events "
                "WHERE aggregate_id = ? ORDER BY event_version DESC LIMIT 1",
                (aggregate_id,)
            )
            hash_row = cur.fetchone()
            current_hash = hash_row[0] if hash_row else GENESIS_HASH

            for event in events:
                # --- Stream gap detection (version continuity) ---
                if event.event_version != current_version + 1:
                    raise StreamVersionConflictError(
                        f"Stream gap for aggregate '{aggregate_id}': "
                        f"expected version {current_version + 1}, "
                        f"got {event.event_version}."
                    )

                # --- Hash chain continuity ---
                if event.previous_event_hash != current_hash:
                    raise StreamVersionConflictError(
                        f"Hash chain broken for aggregate '{aggregate_id}' "
                        f"at event_version {event.event_version}: "
                        f"previous_event_hash mismatch."
                    )

                payload_json = canonical_serialize(event.payload)

                try:
                    cur.execute("""
                        INSERT INTO events
                            (event_id, event_type, event_category, schema_version, occurred_at,
                             aggregate_type, aggregate_id, event_version, causation_id, correlation_id,
                             idempotency_key, previous_event_hash, event_hash, payload)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        event.event_id, event.event_type, event.event_category, event.schema_version,
                        event.occurred_at, event.aggregate_type, event.aggregate_id, event.event_version,
                        event.causation_id, event.correlation_id, event.idempotency_key,
                        event.previous_event_hash, event.event_hash, payload_json
                    ))
                except sqlite3.IntegrityError as e:
                    raise DuplicateEventError(
                        f"Duplicate event rejected for aggregate '{aggregate_id}': {e}"
                    ) from e

                # Outbox entry — written atomically with the event row
                cur.execute("""
                    INSERT INTO event_outbox (outbox_id, event_id, aggregate_id, serialized_event)
                    VALUES (?, ?, ?, ?)
                """, (
                    str(uuid.uuid4()), event.event_id, aggregate_id,
                    canonical_serialize(event.to_dict())
                ))

                # Advance in-loop state for the next iteration's validation
                current_version = event.event_version
                current_hash = event.event_hash
            # Transaction committed automatically by the `with self._conn` context manager


    def get_events(self, aggregate_id: str, from_version: int = 0) -> List[EventEnvelope]:
        """
        Retrieves events for an aggregate in strict version order,
        applying upcast_event() for schema migration compatibility.
        """
        cur = self._conn.cursor()
        cur.execute("""
            SELECT event_id, event_type, event_category, schema_version, occurred_at,
                   aggregate_type, aggregate_id, event_version, causation_id, correlation_id,
                   idempotency_key, previous_event_hash, event_hash, payload
            FROM events
            WHERE aggregate_id = ? AND event_version > ?
            ORDER BY event_version ASC
        """, (aggregate_id, from_version))

        results = []
        for row in cur.fetchall():
            raw = dict(row)
            raw["payload"] = json.loads(raw["payload"])
            raw = upcast_event(raw)
            results.append(EventEnvelope.from_dict(raw))
        return results

    # ------------------------------------------------------------------
    # Snapshot persistence
    # ------------------------------------------------------------------

    def save_snapshot(self, snapshot: Snapshot):
        cur = self._conn.cursor()
        cur.execute("""
            INSERT OR REPLACE INTO snapshots
                (snapshot_id, aggregate_id, version, last_event_hash, state, state_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            snapshot.snapshot_id, snapshot.aggregate_id, snapshot.version,
            snapshot.last_event_hash, canonical_serialize(snapshot.state),
            snapshot.state_hash, snapshot.created_at
        ))
        self._conn.commit()

    def get_latest_snapshot(self, aggregate_id: str) -> Optional[Snapshot]:
        """Returns the highest-version snapshot for an aggregate, or None."""
        cur = self._conn.cursor()
        cur.execute("""
            SELECT snapshot_id, aggregate_id, version, last_event_hash, state, state_hash, created_at
            FROM snapshots
            WHERE aggregate_id = ?
            ORDER BY version DESC
            LIMIT 1
        """, (aggregate_id,))
        row = cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["state"] = json.loads(d["state"])
        return Snapshot.from_dict(d)

    # ------------------------------------------------------------------
    # Outbox management
    # ------------------------------------------------------------------

    def get_pending_outbox(self, limit: int = 50) -> List[dict]:
        """Returns undispatched outbox entries for external publication."""
        cur = self._conn.cursor()
        cur.execute("""
            SELECT outbox_id, event_id, aggregate_id, serialized_event, attempt_count
            FROM event_outbox
            WHERE dispatched = 0
            ORDER BY rowid ASC
            LIMIT ?
        """, (limit,))
        return [dict(row) for row in cur.fetchall()]

    def mark_dispatched(self, outbox_id: str):
        cur = self._conn.cursor()
        cur.execute("""
            UPDATE event_outbox
            SET dispatched = 1, dispatched_at = ?
            WHERE outbox_id = ?
        """, (now_utc_iso(), outbox_id))
        self._conn.commit()

    def mark_failed(self, outbox_id: str, error_message: str):
        cur = self._conn.cursor()
        cur.execute("""
            UPDATE event_outbox
            SET attempt_count = attempt_count + 1, last_attempt_at = ?, error_message = ?
            WHERE outbox_id = ?
        """, (now_utc_iso(), error_message, outbox_id))
        self._conn.commit()

    def close(self):
        self._conn.close()
