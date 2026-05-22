"""
projection_manager.py — Phase 27 Foundation: CQRS Projection Infrastructure

Projection checkpointing infrastructure for GEO's read model layer.

Architecture invariants:
  - Projections are derived views over the immutable event stream.
  - They are NEVER authoritative state. The event store is authority.
  - Each projection tracks its own stream_position checkpoint.
  - Projections can be rebuilt from scratch by replaying from position 0.
  - Projection schema versions are tracked to detect stale read models.
  - Lag is explicitly measured and observable.
  - Projection failures are ISOLATED: one poisoned event must not stall
    other projections or the event stream.
  - Poison events are dead-lettered after MAX_PROJECTION_RETRIES attempts.
  - All operational metadata carries projection_name + schema_version for
    audit traceability and multi-version migration support.

Projection types provided (Phase 27 stubs, ready to be populated):
  - ActiveExecutionProjection   — non-terminal aggregates with current lifecycle state
  - PortfolioExposureProjection — per-symbol position and capital exposure (stub)
  - ExecutionLatencyProjection  — broker round-trip and fill latency percentiles (stub)
  - LifecycleProjection         — aggregate lifecycle state history audit

GEO Constitution reference:
  §1 — Projections are part of the Observability Domain (read-only).
  §9.4 — Snapshots are checkpoints not authority; same applies to projections.
"""

import json
import uuid
import sqlite3
import traceback
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional, Any, Tuple

from backend.app.core.execution.event_store import (
    EventStore,
    EventEnvelope,
    canonical_serialize,
    now_utc_iso,
    AGGREGATE_TYPE_EXECUTION,
    upcast_event,
    build_event,
    EVENT_CATEGORY_SYSTEM,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Registered projection names — used as keys in projection_checkpoints table.
# Include schema_version suffix so version migrations produce independent rows.
PROJECTION_ACTIVE_EXECUTION   = "active_execution_v1"
PROJECTION_PORTFOLIO_EXPOSURE = "portfolio_exposure_v1"
PROJECTION_EXECUTION_LATENCY  = "execution_latency_v1"
PROJECTION_LIFECYCLE          = "lifecycle_audit_v1"

# Maximum per-event retry attempts before an event is dead-lettered for a projection.
MAX_PROJECTION_RETRIES = 3

# Batch size for advance_all() — limits memory per call in large streams.
PROJECTION_ADVANCE_BATCH_SIZE = 500


# ---------------------------------------------------------------------------
# ProjectionCheckpoint
# ---------------------------------------------------------------------------

@dataclass
class ProjectionCheckpoint:
    """
    Durable progress cursor for a single projection.

    Fields:
      projection_name    — unique projection identifier (e.g. active_execution_v1)
      schema_version     — projection schema version; bumped on breaking changes.
                           Changing this triggers rebuild_required = True.
      last_stream_pos    — stream_position of the last successfully processed event
      last_event_id      — event_id of the last successfully processed event
      last_processed_at  — ISO-8601 UTC of last successful advance
      rebuild_required   — True when schema_version changed; triggers full replay
      event_count        — cumulative events processed since last rebuild
      lag_events         — approximate unprocessed events (set by manager)
      rebuilt_at         — ISO-8601 UTC of last full rebuild, or None
      failure_count      — cumulative projection-level failures (for observability)
    """
    projection_name:   str
    schema_version:    str
    last_stream_pos:   int = 0
    last_event_id:     Optional[str] = None
    last_processed_at: Optional[str] = None
    rebuild_required:  bool = False
    event_count:       int = 0
    lag_events:        int = 0
    rebuilt_at:        Optional[str] = None
    failure_count:     int = 0

    # Projection identity metadata — emitted in all operational logs/events.
    @property
    def identity(self) -> dict:
        """Canonical metadata block for operational emission."""
        return {
            "projection_name": self.projection_name,
            "schema_version": self.schema_version,
            "last_stream_pos": self.last_stream_pos,
        }

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ProjectionCheckpoint":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def advance(self, stream_position: int, event_id: str) -> "ProjectionCheckpoint":
        """Returns a new checkpoint advanced to the given stream position."""
        return ProjectionCheckpoint(
            projection_name=self.projection_name,
            schema_version=self.schema_version,
            last_stream_pos=stream_position,
            last_event_id=event_id,
            last_processed_at=now_utc_iso(),
            rebuild_required=self.rebuild_required,
            event_count=self.event_count + 1,
            lag_events=max(0, self.lag_events - 1),
            rebuilt_at=self.rebuilt_at,
            failure_count=self.failure_count,
        )

    def with_failure(self) -> "ProjectionCheckpoint":
        """Returns a checkpoint with incremented failure_count (checkpoint NOT advanced)."""
        return ProjectionCheckpoint(
            projection_name=self.projection_name,
            schema_version=self.schema_version,
            last_stream_pos=self.last_stream_pos,
            last_event_id=self.last_event_id,
            last_processed_at=self.last_processed_at,
            rebuild_required=self.rebuild_required,
            event_count=self.event_count,
            lag_events=self.lag_events,
            rebuilt_at=self.rebuilt_at,
            failure_count=self.failure_count + 1,
        )

    def mark_rebuilt(self) -> "ProjectionCheckpoint":
        return ProjectionCheckpoint(
            projection_name=self.projection_name,
            schema_version=self.schema_version,
            last_stream_pos=self.last_stream_pos,
            last_event_id=self.last_event_id,
            last_processed_at=self.last_processed_at,
            rebuild_required=False,
            event_count=self.event_count,
            lag_events=0,
            rebuilt_at=now_utc_iso(),
            failure_count=0,
        )


# ---------------------------------------------------------------------------
# ProjectionFailure — dead-letter record
# ---------------------------------------------------------------------------

@dataclass
class ProjectionFailure:
    """
    Records a single failed event application attempt for a projection.

    A failure is recorded when projection.handle() raises.
    After MAX_PROJECTION_RETRIES failures for the same (projection, event_id),
    the event is dead-lettered: the checkpoint IS advanced past it (skipped),
    a ProjectionFailure row is written, and the manager emits an operational log.

    This preserves stream advancement for all healthy events while flagging
    the poisoned event for operator investigation.

    Fields:
      failure_id       — unique failure record ID
      projection_name  — which projection failed
      schema_version   — projection schema version at time of failure
      stream_position  — stream_position of the failing event
      event_id         — event_id of the failing event
      event_type       — human-readable event type for diagnosis
      error_message    — exception message
      stack_trace      — full traceback for operator forensics
      attempt_count    — number of times this (projection, event) has been attempted
      dead_lettered    — True once attempt_count >= MAX_PROJECTION_RETRIES
      first_failed_at  — ISO-8601 UTC of first failure
      last_failed_at   — ISO-8601 UTC of most recent failure
    """
    failure_id:      str
    projection_name: str
    schema_version:  str
    stream_position: int
    event_id:        str
    event_type:      str
    error_message:   str
    stack_trace:     str
    attempt_count:   int
    dead_lettered:   bool
    first_failed_at: str
    last_failed_at:  str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ProjectionFailure":
        return cls(**data)


# ---------------------------------------------------------------------------
# ProjectionStore — checkpoint + failure persistence layer
# ---------------------------------------------------------------------------

class ProjectionStore:
    """
    SQLite-backed projection checkpoint registry with failure tracking.

    Tables:
      projection_checkpoints — one row per projection, upserted on each advance
      projection_failures    — one row per (projection_name, event_id) failure record

    Failure isolation guarantee:
      A failure in one projection never rolls back or blocks another.
      ProjectionManager catches exceptions per-projection and records them here.
    """

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._create_schema()

    def _create_schema(self):
        # Checkpoint table
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS projection_checkpoints (
                projection_name   TEXT PRIMARY KEY,
                schema_version    TEXT NOT NULL,
                last_stream_pos   INTEGER NOT NULL DEFAULT 0,
                last_event_id     TEXT NULL,
                last_processed_at TEXT NULL,
                rebuild_required  INTEGER NOT NULL DEFAULT 0,
                event_count       INTEGER NOT NULL DEFAULT 0,
                lag_events        INTEGER NOT NULL DEFAULT 0,
                rebuilt_at        TEXT NULL,
                failure_count     INTEGER NOT NULL DEFAULT 0
            )
        """)

        # Dead-letter / failure table
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS projection_failures (
                failure_id       TEXT PRIMARY KEY,
                projection_name  TEXT NOT NULL,
                schema_version   TEXT NOT NULL,
                stream_position  INTEGER NOT NULL,
                event_id         TEXT NOT NULL,
                event_type       TEXT NOT NULL,
                error_message    TEXT NOT NULL,
                stack_trace      TEXT NOT NULL,
                attempt_count    INTEGER NOT NULL DEFAULT 1,
                dead_lettered    INTEGER NOT NULL DEFAULT 0,
                first_failed_at  TEXT NOT NULL,
                last_failed_at   TEXT NOT NULL,
                UNIQUE (projection_name, event_id)
            )
        """)
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pf_proj_name "
            "ON projection_failures (projection_name)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pf_dead_lettered "
            "ON projection_failures (dead_lettered)"
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Checkpoint operations
    # ------------------------------------------------------------------

    def get_checkpoint(self, projection_name: str) -> Optional[ProjectionCheckpoint]:
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM projection_checkpoints WHERE projection_name = ?",
            (projection_name,)
        )
        row = cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["rebuild_required"] = bool(d["rebuild_required"])
        return ProjectionCheckpoint.from_dict(d)

    def save_checkpoint(self, checkpoint: ProjectionCheckpoint) -> None:
        """Upserts a projection checkpoint atomically."""
        self._conn.execute("""
            INSERT INTO projection_checkpoints
                (projection_name, schema_version, last_stream_pos, last_event_id,
                 last_processed_at, rebuild_required, event_count, lag_events,
                 rebuilt_at, failure_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(projection_name) DO UPDATE SET
                schema_version    = excluded.schema_version,
                last_stream_pos   = excluded.last_stream_pos,
                last_event_id     = excluded.last_event_id,
                last_processed_at = excluded.last_processed_at,
                rebuild_required  = excluded.rebuild_required,
                event_count       = excluded.event_count,
                lag_events        = excluded.lag_events,
                rebuilt_at        = excluded.rebuilt_at,
                failure_count     = excluded.failure_count
        """, (
            checkpoint.projection_name,
            checkpoint.schema_version,
            checkpoint.last_stream_pos,
            checkpoint.last_event_id,
            checkpoint.last_processed_at,
            int(checkpoint.rebuild_required),
            checkpoint.event_count,
            checkpoint.lag_events,
            checkpoint.rebuilt_at,
            checkpoint.failure_count,
        ))
        self._conn.commit()

    def get_all_checkpoints(self) -> List[ProjectionCheckpoint]:
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM projection_checkpoints ORDER BY projection_name")
        result = []
        for row in cur.fetchall():
            d = dict(row)
            d["rebuild_required"] = bool(d["rebuild_required"])
            result.append(ProjectionCheckpoint.from_dict(d))
        return result

    def mark_rebuild_required(self, projection_name: str, reason: str = "schema_changed") -> None:
        self._conn.execute("""
            UPDATE projection_checkpoints
            SET rebuild_required = 1
            WHERE projection_name = ?
        """, (projection_name,))
        self._conn.commit()

    # ------------------------------------------------------------------
    # Failure operations
    # ------------------------------------------------------------------

    def get_failure(
        self, projection_name: str, event_id: str
    ) -> Optional[ProjectionFailure]:
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM projection_failures "
            "WHERE projection_name = ? AND event_id = ?",
            (projection_name, event_id)
        )
        row = cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["dead_lettered"] = bool(d["dead_lettered"])
        return ProjectionFailure.from_dict(d)

    def record_failure(
        self,
        projection_name: str,
        schema_version: str,
        stream_position: int,
        event_id: str,
        event_type: str,
        error_message: str,
        stack_trace: str,
    ) -> ProjectionFailure:
        """
        Upserts a failure record. Returns the updated record with current attempt_count.
        Sets dead_lettered = True once attempt_count >= MAX_PROJECTION_RETRIES.
        """
        now = now_utc_iso()
        existing = self.get_failure(projection_name, event_id)

        if existing is None:
            attempt_count = 1
            dead_lettered = attempt_count >= MAX_PROJECTION_RETRIES
            failure_id = str(uuid.uuid4())
            self._conn.execute("""
                INSERT INTO projection_failures
                    (failure_id, projection_name, schema_version, stream_position,
                     event_id, event_type, error_message, stack_trace,
                     attempt_count, dead_lettered, first_failed_at, last_failed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                failure_id, projection_name, schema_version, stream_position,
                event_id, event_type, error_message, stack_trace,
                attempt_count, int(dead_lettered), now, now
            ))
        else:
            attempt_count = existing.attempt_count + 1
            dead_lettered = attempt_count >= MAX_PROJECTION_RETRIES
            failure_id = existing.failure_id
            self._conn.execute("""
                UPDATE projection_failures
                SET error_message = ?, stack_trace = ?, attempt_count = ?,
                    dead_lettered = ?, last_failed_at = ?
                WHERE projection_name = ? AND event_id = ?
            """, (
                error_message, stack_trace, attempt_count,
                int(dead_lettered), now,
                projection_name, event_id
            ))

        self._conn.commit()

        return ProjectionFailure(
            failure_id=failure_id,
            projection_name=projection_name,
            schema_version=schema_version,
            stream_position=stream_position,
            event_id=event_id,
            event_type=event_type,
            error_message=error_message,
            stack_trace=stack_trace,
            attempt_count=attempt_count,
            dead_lettered=dead_lettered,
            first_failed_at=existing.first_failed_at if existing else now,
            last_failed_at=now,
        )

    def get_dead_letters(
        self, projection_name: Optional[str] = None
    ) -> List[ProjectionFailure]:
        """Returns all dead-lettered events, optionally filtered by projection."""
        cur = self._conn.cursor()
        if projection_name:
            cur.execute(
                "SELECT * FROM projection_failures "
                "WHERE dead_lettered = 1 AND projection_name = ? "
                "ORDER BY stream_position ASC",
                (projection_name,)
            )
        else:
            cur.execute(
                "SELECT * FROM projection_failures WHERE dead_lettered = 1 "
                "ORDER BY stream_position ASC"
            )
        result = []
        for row in cur.fetchall():
            d = dict(row)
            d["dead_lettered"] = bool(d["dead_lettered"])
            result.append(ProjectionFailure.from_dict(d))
        return result

    def get_active_failures(self, projection_name: str) -> List[ProjectionFailure]:
        """Returns non-dead-lettered failures (events still being retried)."""
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM projection_failures "
            "WHERE dead_lettered = 0 AND projection_name = ? "
            "ORDER BY stream_position ASC",
            (projection_name,)
        )
        result = []
        for row in cur.fetchall():
            d = dict(row)
            d["dead_lettered"] = bool(d["dead_lettered"])
            result.append(ProjectionFailure.from_dict(d))
        return result

    def clear_failure(self, projection_name: str, event_id: str) -> None:
        """Removes a single failure/dead-letter record."""
        self._conn.execute(
            "DELETE FROM projection_failures WHERE projection_name = ? AND event_id = ?",
            (projection_name, event_id)
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


# ---------------------------------------------------------------------------
# Projection advance result
# ---------------------------------------------------------------------------

@dataclass
class ProjectionAdvanceResult:
    """
    Result summary for a single projection advance cycle.
    Carries projection identity metadata for operational logging.
    """
    projection_name: str
    schema_version: str
    events_processed: int = 0
    events_skipped_dead_letter: int = 0
    events_failed_retry: int = 0
    error: Optional[str] = None   # set when the projection itself errored catastrophically

    @property
    def identity(self) -> dict:
        return {
            "projection_name": self.projection_name,
            "schema_version": self.schema_version,
        }

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# BaseProjection — abstract projection interface
# ---------------------------------------------------------------------------

class BaseProjection:
    """
    Abstract base for all GEO CQRS read-model projections.

    Subclasses implement:
      name: str           — must match a PROJECTION_* constant (includes version suffix)
      schema_version: str — bump on breaking read-model schema changes
      handle(event, stream_position) — apply one event; must be idempotent
      rebuild()           — reset internal state for full replay from stream_position=0
      get_state()         — returns current read model as a serializable dict

    Projection identity is carried in `name` and `schema_version` and is
    emitted in all operational logs/events for audit traceability.
    """

    name: str = "base_projection"
    schema_version: str = "v1"

    def __init__(self, instance_id: Optional[str] = None):
        self.instance_id = instance_id or f"inst_{uuid.uuid4().hex[:8]}"

    def handle(self, event: EventEnvelope, stream_position: int) -> None:
        """Apply one event to the read model. Must be idempotent."""
        raise NotImplementedError

    def rebuild(self) -> None:
        """Reset internal state for a full replay from stream_position=0."""
        raise NotImplementedError

    def get_state(self) -> dict:
        """Returns the current read model state as a serializable dict."""
        raise NotImplementedError

    @property
    def identity(self) -> dict:
        """Canonical projection identity block for embedding in operational metadata."""
        return {"projection_name": self.name, "schema_version": self.schema_version}


# ---------------------------------------------------------------------------
# ActiveExecutionProjection
# ---------------------------------------------------------------------------

class ActiveExecutionProjection(BaseProjection):
    """
    Tracks all non-terminal execution aggregates and their current lifecycle state.

    Updated on: OrderIntentSubmitted, ExecutionReportReceived, ReconciliationCompleted.
    Terminal outcomes remove the aggregate from the read model.

    Identity: projection_name=active_execution_v1, schema_version=v1
    """
    name = PROJECTION_ACTIVE_EXECUTION
    schema_version = "v1"

    def __init__(self, instance_id: Optional[str] = None):
        super().__init__(instance_id)
        self._executions: Dict[str, dict] = {}  # aggregate_id → state dict

    def handle(self, event: EventEnvelope, stream_position: int) -> None:
        agg_id = event.aggregate_id
        p = event.payload

        if event.event_type == "OrderIntentSubmitted":
            self._executions[agg_id] = {
                "aggregate_id": agg_id,
                "lifecycle_state": "EXECUTING",
                "broker_order_id": p.get("broker_order_id"),
                "symbol": p.get("symbol"),
                "side": p.get("side"),
                "qty": p.get("qty"),
                "submitted_at": event.occurred_at,
                "last_event_version": event.event_version,
                "last_updated_at": event.occurred_at,
                # Projection identity — traceable to schema_version
                "_projection": self.name,
                "_projection_schema": self.schema_version,
                "_stream_pos": stream_position,
            }

        elif event.event_type == "ExecutionReportReceived":
            if agg_id in self._executions:
                state = self._executions[agg_id].copy()
                state.update({
                    "broker_status": p.get("broker_status", ""),
                    "filled_qty": p.get("filled_qty", 0),
                    "remaining_qty": p.get("remaining_qty", 0),
                    "last_event_version": event.event_version,
                    "last_updated_at": event.occurred_at,
                    "_stream_pos": stream_position,
                })
                self._executions[agg_id] = state

        elif event.event_type == "ReconciliationCompleted":
            recon_state = p.get("reconciliation_state", "")
            terminal_outcomes = {"EXACT_FILL", "OVERFILL", "REJECTED", "CANCELLED", "NO_FILL"}
            if recon_state in terminal_outcomes:
                self._executions.pop(agg_id, None)

    def rebuild(self) -> None:
        self._executions = {}

    def get_state(self) -> dict:
        return dict(self._executions)

    def get_active_aggregate_ids(self) -> List[str]:
        return list(self._executions.keys())


# ---------------------------------------------------------------------------
# LifecycleProjection
# ---------------------------------------------------------------------------

class LifecycleProjection(BaseProjection):
    """
    Append-only audit log of all lifecycle state transitions per aggregate.

    Enables forensic timeline reconstruction, temporal debugging, and causality tracing.
    Every event is recorded — not just state transitions — to support exact replay
    visualization and broker divergence analysis.

    Identity: projection_name=lifecycle_audit_v1, schema_version=v1
    """
    name = PROJECTION_LIFECYCLE
    schema_version = "v1"

    def __init__(self, instance_id: Optional[str] = None):
        super().__init__(instance_id)
        self._history: Dict[str, List[dict]] = {}  # aggregate_id → [entry, ...]

    def handle(self, event: EventEnvelope, stream_position: int) -> None:
        agg_id = event.aggregate_id
        if agg_id not in self._history:
            self._history[agg_id] = []
        self._history[agg_id].append({
            "event_type": event.event_type,
            "event_category": event.event_category,
            "event_version": event.event_version,
            "stream_position": stream_position,
            "occurred_at": event.occurred_at,
            "event_id": event.event_id,
            "causation_id": event.causation_id,
            "correlation_id": event.correlation_id,
            # Projection identity in every timeline entry
            "_projection": self.name,
            "_projection_schema": self.schema_version,
        })

    def rebuild(self) -> None:
        self._history = {}

    def get_state(self) -> dict:
        return dict(self._history)

    def get_aggregate_history(self, aggregate_id: str) -> List[dict]:
        return list(self._history.get(aggregate_id, []))


# ---------------------------------------------------------------------------
# ProjectionManager — orchestrates projection advancement with failure isolation
# ---------------------------------------------------------------------------

class ProjectionManager:
    """
    Coordinates checkpoint tracking and event dispatch across all registered projections.

    Key design properties:
      1. Failure isolation — exceptions in one projection are caught, recorded, and
         do not affect other projections or the event stream.
      2. Poison event dead-lettering — after MAX_PROJECTION_RETRIES failed attempts on
         the same (projection, event), the checkpoint is advanced past it and a
         ProjectionFailure dead-letter record is written.
      3. Per-event projection identity metadata — all operational results carry
         projection_name + schema_version for audit traceability and multi-version
         migration support.
      4. Lag measurement — lag = max stream_position − projection.last_stream_pos.
      5. Schema drift detection — if a projection's schema_version changes between
         restarts, rebuild_required is set automatically.

    Usage:
        pm = ProjectionManager(event_store, projection_store)
        pm.register(ActiveExecutionProjection())
        pm.register(LifecycleProjection())
        results = pm.advance_all()   # Dict[str, ProjectionAdvanceResult]
    """

    def __init__(self, event_store: EventStore, projection_store: ProjectionStore):
        self.event_store = event_store
        self.projection_store = projection_store
        self._projections: Dict[str, BaseProjection] = {}

    def register(self, projection: BaseProjection) -> None:
        """
        Register a projection. Automatically detects schema version drift and flags
        rebuild_required. Emits identity metadata for observability.
        """
        self._projections[projection.name] = projection

        existing = self.projection_store.get_checkpoint(projection.name)
        if existing is None:
            self.projection_store.save_checkpoint(ProjectionCheckpoint(
                projection_name=projection.name,
                schema_version=projection.schema_version,
            ))
        elif existing.schema_version != projection.schema_version:
            # Schema drift — flag for rebuild so stale read model is reset
            self.projection_store.mark_rebuild_required(
                projection.name, reason="schema_version_mismatch"
            )

    def advance_all(self) -> Dict[str, "ProjectionAdvanceResult"]:
        """
        Advances every registered projection to the current event stream head.

        Each projection is advanced independently. Failures in one projection
        do not block others (failure isolation invariant).

        Returns Dict[projection_name, ProjectionAdvanceResult].
        """
        results = {}
        for name, projection in self._projections.items():
            checkpoint = self.projection_store.get_checkpoint(name)
            if checkpoint is None:
                checkpoint = ProjectionCheckpoint(
                    projection_name=name,
                    schema_version=projection.schema_version,
                )

            if checkpoint.rebuild_required:
                projection.rebuild()
                checkpoint = ProjectionCheckpoint(
                    projection_name=name,
                    schema_version=projection.schema_version,
                ).mark_rebuilt()
                self.projection_store.save_checkpoint(checkpoint)

            result = ProjectionAdvanceResult(
                projection_name=name,
                schema_version=projection.schema_version,
            )

            try:
                self._advance_projection(projection, checkpoint, result)
            except Exception as e:
                # Catastrophic projection-level error (e.g. database failure).
                # Record it but do NOT re-raise — other projections continue.
                result.error = f"{type(e).__name__}: {e}"

            results[name] = result

        return results

    def _advance_projection(
        self,
        projection: BaseProjection,
        checkpoint: ProjectionCheckpoint,
        result: ProjectionAdvanceResult,
        max_stream_pos: Optional[int] = None,
    ) -> None:
        """
        Fetches new events since checkpoint.last_stream_pos and dispatches them.

        Per-event failure handling:
          - On exception from handle(), record a ProjectionFailure.
          - If attempt_count < MAX_PROJECTION_RETRIES: do NOT advance the checkpoint.
            The event will be retried on the next advance_all() call.
          - If attempt_count >= MAX_PROJECTION_RETRIES: dead-letter the event,
            advance the checkpoint past it, and continue.
        """
        cur = self.event_store._conn.cursor()
        query = """
            SELECT stream_position, event_id, event_type, event_category, schema_version,
                   occurred_at, aggregate_type, aggregate_id, event_version,
                   causation_id, correlation_id, idempotency_key,
                   previous_event_hash, event_hash, payload
            FROM events
            WHERE stream_position > ?
        """
        params = [checkpoint.last_stream_pos]
        if max_stream_pos is not None:
            query += " AND stream_position <= ?"
            params.append(max_stream_pos)
        query += " ORDER BY stream_position ASC LIMIT ?"
        params.append(PROJECTION_ADVANCE_BATCH_SIZE)

        cur.execute(query, tuple(params))

        updated_checkpoint = checkpoint

        for row in cur.fetchall():
            raw = dict(row)
            stream_pos = raw.pop("stream_position")
            raw["payload"] = json.loads(raw["payload"])
            raw = upcast_event(raw)
            envelope = EventEnvelope.from_dict(raw)

            # Check if this event has already been dead-lettered for this projection
            existing_failure = self.projection_store.get_failure(
                projection.name, envelope.event_id
            )
            if existing_failure and existing_failure.dead_lettered:
                # Skip dead-lettered event and advance checkpoint past it
                updated_checkpoint = updated_checkpoint.advance(stream_pos, envelope.event_id)
                result.events_skipped_dead_letter += 1
                self.projection_store.save_checkpoint(updated_checkpoint)
                continue

            try:
                projection.handle(envelope, stream_pos)
                updated_checkpoint = updated_checkpoint.advance(stream_pos, envelope.event_id)
                result.events_processed += 1
                self.projection_store.save_checkpoint(updated_checkpoint)

            except Exception as exc:
                tb = traceback.format_exc()
                failure = self.projection_store.record_failure(
                    projection_name=projection.name,
                    schema_version=projection.schema_version,
                    stream_position=stream_pos,
                    event_id=envelope.event_id,
                    event_type=envelope.event_type,
                    error_message=str(exc),
                    stack_trace=tb,
                )

                updated_checkpoint = updated_checkpoint.with_failure()

                if failure.dead_lettered:
                    # Max retries exceeded — skip and advance past the poison event
                    updated_checkpoint = updated_checkpoint.advance(stream_pos, envelope.event_id)
                    result.events_skipped_dead_letter += 1
                else:
                    # Under retry limit — do NOT advance checkpoint; will retry next cycle
                    result.events_failed_retry += 1

                self.projection_store.save_checkpoint(updated_checkpoint)

                # Stop processing further events for this projection on any failure
                # (prevents cascading failures from dependent sequential events)
                break

    def get_lag(self) -> Dict[str, int]:
        """
        Returns exact event lag per projection.
        lag = global max stream_position − projection.last_stream_pos

        Zero means the projection is at the stream head.
        """
        cur = self.event_store._conn.cursor()
        cur.execute("SELECT MAX(stream_position) FROM events")
        row = cur.fetchone()
        max_pos = row[0] if row[0] is not None else 0

        lag = {}
        for name in self._projections:
            checkpoint = self.projection_store.get_checkpoint(name)
            cp_pos = checkpoint.last_stream_pos if checkpoint else 0
            lag[name] = max(0, max_pos - cp_pos)
        return lag

    def get_health(self) -> Dict[str, dict]:
        """
        Returns a health summary per projection including identity metadata,
        lag, failure counts, and dead-letter status.
        """
        lag = self.get_lag()
        health = {}
        for name, projection in self._projections.items():
            checkpoint = self.projection_store.get_checkpoint(name)
            dead_letters = self.projection_store.get_dead_letters(name)
            active_failures = self.projection_store.get_active_failures(name)
            health[name] = {
                # Projection identity
                "projection_name": name,
                "schema_version": projection.schema_version,
                # Stream position
                "last_stream_pos": checkpoint.last_stream_pos if checkpoint else 0,
                "lag_events": lag.get(name, 0),
                # Reliability
                "event_count": checkpoint.event_count if checkpoint else 0,
                "failure_count": checkpoint.failure_count if checkpoint else 0,
                "dead_letter_count": len(dead_letters),
                "active_retry_count": len(active_failures),
                "rebuild_required": checkpoint.rebuild_required if checkpoint else False,
                # Timestamps
                "last_processed_at": checkpoint.last_processed_at if checkpoint else None,
                "rebuilt_at": checkpoint.rebuilt_at if checkpoint else None,
            }
        return health

    def get_projection(self, name: str) -> Optional[BaseProjection]:
        return self._projections.get(name)

    # ------------------------------------------------------------------
    # Operator Repair Commands (Auditable / Event-Aware)
    # ------------------------------------------------------------------

    def _emit_repair_event(
        self,
        projection_name: str,
        event_type: str,
        payload: dict,
        causation_id: Optional[str] = None,
        correlation_id: Optional[str] = None
    ) -> None:
        """Helper to build and save a SYSTEM repair/observability event for a projection."""
        latest_ver = self.event_store.get_latest_version(projection_name)
        latest_hash = self.event_store.get_latest_event_hash(projection_name)

        event = build_event(
            event_type=event_type,
            event_category=EVENT_CATEGORY_SYSTEM,
            aggregate_type="PROJECTION",
            aggregate_id=projection_name,
            event_version=latest_ver + 1,
            payload=payload,
            previous_event_hash=latest_hash,
            correlation_id=correlation_id or str(uuid.uuid4()),
            causation_id=causation_id or str(uuid.uuid4()),
            schema_version="v1",
        )
        self.event_store.save_events(projection_name, [event])

    def skip_event(self, projection_name: str, event_id: str) -> None:
        """
        Force-skips a stuck event by immediately dead-lettering it.
        """
        projection = self.get_projection(projection_name)
        if not projection:
            raise ValueError(f"Projection {projection_name} not registered.")

        cur = self.event_store._conn.cursor()
        cur.execute(
            "SELECT stream_position, event_type, schema_version, correlation_id, causation_id FROM events WHERE event_id = ?",
            (event_id,)
        )
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Event {event_id} not found in event store.")
        stream_pos, event_type, schema_version, corr_id, caus_id = row

        # Force dead-letter by recording failures up to the retry limit
        for _ in range(MAX_PROJECTION_RETRIES):
            self.projection_store.record_failure(
                projection_name=projection_name,
                schema_version=schema_version,
                stream_position=stream_pos,
                event_id=event_id,
                event_type=event_type,
                error_message="Manually skipped by operator.",
                stack_trace="Operator invoked skip_event() command.",
            )

        # Emit ProjectionEventSkipped (SYSTEM event) causally linked to target event
        payload = {
            "projection_name": projection_name,
            "schema_version": projection.schema_version,
            "instance_id": projection.instance_id,
            "target_event_id": event_id,
            "target_stream_position": stream_pos,
            "reason": "Operator manually invoked skip_event()",
        }
        self._emit_repair_event(
            projection_name=projection_name,
            event_type="ProjectionEventSkipped",
            payload=payload,
            causation_id=event_id,
            correlation_id=corr_id,
        )

    def retry_dead_letter(self, projection_name: str, event_id: str) -> None:
        """
        Resets attempt count and rewinds the projection cursor to reprocess a previously failed event.
        """
        projection = self.get_projection(projection_name)
        if not projection:
            raise ValueError(f"Projection {projection_name} not registered.")

        failure = self.projection_store.get_failure(projection_name, event_id)
        if not failure:
            raise ValueError(f"No failure record found for projection {projection_name} and event {event_id}.")

        # Fetch target event correlation context
        cur = self.event_store._conn.cursor()
        cur.execute(
            "SELECT correlation_id FROM events WHERE event_id = ?",
            (event_id,)
        )
        row = cur.fetchone()
        corr_id = row[0] if row else str(uuid.uuid4())

        # 1. Clear the failure record
        self.projection_store.clear_failure(projection_name, event_id)

        # 2. Rewind the cursor if it has advanced past this event
        checkpoint = self.projection_store.get_checkpoint(projection_name)
        if checkpoint and checkpoint.last_stream_pos >= failure.stream_position:
            new_pos = failure.stream_position - 1
            last_event_id = None
            if new_pos > 0:
                cur = self.event_store._conn.cursor()
                cur.execute("SELECT event_id FROM events WHERE stream_position = ?", (new_pos,))
                row = cur.fetchone()
                last_event_id = row[0] if row else None

            updated_checkpoint = ProjectionCheckpoint(
                projection_name=checkpoint.projection_name,
                schema_version=checkpoint.schema_version,
                last_stream_pos=new_pos,
                last_event_id=last_event_id,
                last_processed_at=now_utc_iso(),
                rebuild_required=checkpoint.rebuild_required,
                event_count=checkpoint.event_count,
                lag_events=checkpoint.lag_events,
                rebuilt_at=checkpoint.rebuilt_at,
                failure_count=0,
            )
            self.projection_store.save_checkpoint(updated_checkpoint)

        # Emit ProjectionDeadLetterRetried (SYSTEM event) causally linked
        payload = {
            "projection_name": projection_name,
            "schema_version": projection.schema_version,
            "instance_id": projection.instance_id,
            "target_event_id": event_id,
            "target_stream_position": failure.stream_position,
        }
        self._emit_repair_event(
            projection_name=projection_name,
            event_type="ProjectionDeadLetterRetried",
            payload=payload,
            causation_id=event_id,
            correlation_id=corr_id,
        )

    def rebuild_from_scratch(self, projection_name: str) -> None:
        """
        Triggers a full purge and re-applies the event stream from position 0.
        """
        projection = self.get_projection(projection_name)
        if not projection:
            raise ValueError(f"Projection {projection_name} not registered.")

        # Emit ProjectionRebuildStarted (SYSTEM event)
        start_payload = {
            "projection_name": projection_name,
            "schema_version": projection.schema_version,
            "instance_id": projection.instance_id,
        }
        rebuild_corr_id = str(uuid.uuid4())
        self._emit_repair_event(
            projection_name=projection_name,
            event_type="ProjectionRebuildStarted",
            payload=start_payload,
            correlation_id=rebuild_corr_id,
        )

        # 1. Purge the read model's in-memory/internal state
        projection.rebuild()

        # 2. Reset checkpoint to 0
        checkpoint = ProjectionCheckpoint(
            projection_name=projection.name,
            schema_version=projection.schema_version,
            last_stream_pos=0,
            last_event_id=None,
            last_processed_at=None,
            rebuild_required=False,
            event_count=0,
            lag_events=0,
            rebuilt_at=now_utc_iso(),
            failure_count=0,
        ).mark_rebuilt()
        self.projection_store.save_checkpoint(checkpoint)

        # 3. Clear failure records
        self.projection_store._conn.execute(
            "DELETE FROM projection_failures WHERE projection_name = ?",
            (projection_name,)
        )
        self.projection_store._conn.commit()

        # Emit ProjectionRebuildCompleted (SYSTEM event)
        comp_payload = {
            "projection_name": projection_name,
            "schema_version": projection.schema_version,
            "instance_id": projection.instance_id,
        }
        self._emit_repair_event(
            projection_name=projection_name,
            event_type="ProjectionRebuildCompleted",
            payload=comp_payload,
            correlation_id=rebuild_corr_id,
        )

    def patch_checkpoint(self, projection_name: str, stream_position: int) -> None:
        """
        Manually shifts the progress cursor to skip or reprocess historical stream slices.
        """
        projection = self.get_projection(projection_name)
        if not projection:
            raise ValueError(f"Projection {projection_name} not registered.")

        checkpoint = self.projection_store.get_checkpoint(projection_name)
        prev_pos = checkpoint.last_stream_pos if checkpoint else 0

        last_event_id = None
        corr_id = str(uuid.uuid4())
        if stream_position > 0:
            cur = self.event_store._conn.cursor()
            cur.execute("SELECT event_id, correlation_id FROM events WHERE stream_position = ?", (stream_position,))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"No event found at stream position {stream_position} in event store.")
            last_event_id, corr_id = row

        updated_checkpoint = ProjectionCheckpoint(
            projection_name=checkpoint.projection_name if checkpoint else projection_name,
            schema_version=checkpoint.schema_version if checkpoint else projection.schema_version,
            last_stream_pos=stream_position,
            last_event_id=last_event_id,
            last_processed_at=now_utc_iso(),
            rebuild_required=checkpoint.rebuild_required if checkpoint else False,
            event_count=checkpoint.event_count if checkpoint else 0,
            lag_events=0,
            rebuilt_at=checkpoint.rebuilt_at if checkpoint else None,
            failure_count=0,
        )
        self.projection_store.save_checkpoint(updated_checkpoint)

        # Clear failures that occur strictly after the patched position
        self.projection_store._conn.execute(
            "DELETE FROM projection_failures WHERE projection_name = ? AND stream_position > ?",
            (projection_name, stream_position)
        )
        self.projection_store._conn.commit()

        # Emit ProjectionCheckpointPatched (SYSTEM event) causally linked
        payload = {
            "projection_name": projection_name,
            "schema_version": projection.schema_version,
            "instance_id": projection.instance_id,
            "target_event_id": last_event_id,
            "target_stream_position": stream_position,
            "previous_stream_position": prev_pos,
        }
        self._emit_repair_event(
            projection_name=projection_name,
            event_type="ProjectionCheckpointPatched",
            payload=payload,
            causation_id=last_event_id or str(uuid.uuid4()),
            correlation_id=corr_id,
        )


