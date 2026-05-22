"""
execution_aggregate.py — Phase 26: Event-Sourced Execution Aggregate

Pure deterministic projection of an execution stream.

Key invariants:
  - ExecutionAggregate is a reducer: it applies events, never queries external state.
  - reconstruct_from_history() validates the hash chain and version sequence before apply().
  - TERMINAL_STATES are immutable; any state-transition event on a terminal aggregate raises.
  - Snapshots checkpoint the chain; replay resumes from snapshot + tail events.

Architecture Constitution reference:
  §4 — FILLED is terminal; only CANCELLED/REJECTED may transition to RELEASED.
  §3 — Events are logged before state is changed (journal-first policy).
  §2 — Lineage must be traceable from allocation_plan_id through to reconciliation_id.
"""

import uuid
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Set

from backend.app.core.execution.event_store import (
    EventEnvelope,
    Snapshot,
    build_snapshot,
    compute_hash,
    canonical_serialize,
    GENESIS_HASH,
    AGGREGATE_TYPE_EXECUTION,
    EVENT_CATEGORY_DOMAIN,
    EVENT_CATEGORY_INTEGRATION,
    EVENT_CATEGORY_SYSTEM,
    SNAPSHOT_CADENCE,
)
from backend.app.core.execution.execution_state_machine import (
    ExecutionStateMachine,
    ExecutionLifecycleState,
)
from backend.app.core.execution.broker_adapter import ExecutionReport, BrokerOrderStatus
from backend.app.core.execution.execution_lineage import ExecutionLineage
from backend.app.models.lifecycle import BrokerOrderStatus as BrokerOrderStatusAlias

# ---------------------------------------------------------------------------
# Terminal States
# ---------------------------------------------------------------------------

TERMINAL_STATES: Set[ExecutionLifecycleState] = {
    ExecutionLifecycleState.FILLED,
    ExecutionLifecycleState.RELEASED,
    ExecutionLifecycleState.CANCELLED,
    ExecutionLifecycleState.REJECTED,
}

# Domain event types
ET_ORDER_INTENT_SUBMITTED = "OrderIntentSubmitted"
ET_EXECUTION_REPORT_RECEIVED = "ExecutionReportReceived"
ET_RECONCILIATION_COMPLETED = "ReconciliationCompleted"

# System/recovery event types (handled but do not mutate domain state)
ET_EXECUTION_RECOVERY_STARTED = "ExecutionRecoveryStarted"
ET_EXECUTION_RECOVERY_COMPLETED = "ExecutionRecoveryCompleted"
ET_SNAPSHOT_CREATED = "SnapshotCreated"
ET_SNAPSHOT_RESTORED = "SnapshotRestored"
ET_BROKER_STATE_QUERIED = "BrokerStateQueried"
ET_RECOVERY_GAP_DETECTED = "RecoveryGapDetected"
ET_DUPLICATE_EVENT_REJECTED = "DuplicateEventRejected"
ET_REPLAY_INTEGRITY_CHECK_FAILED = "ReplayIntegrityCheckFailed"


class TerminalStateViolationError(Exception):
    """Raised when a state-transition event is applied to a terminal aggregate."""


class ReplayIntegrityError(Exception):
    """Raised when hash chain or version sequence validation fails during replay."""


# ---------------------------------------------------------------------------
# ExecutionAggregate
# ---------------------------------------------------------------------------

class ExecutionAggregate:
    """
    Pure deterministic projection of an execution event stream.

    State is built entirely by replaying events through apply().
    Never query external systems, databases, or broker adapters from inside apply().
    """

    def __init__(self, aggregate_id: str):
        self.aggregate_id = aggregate_id
        self.version: int = 0
        self.last_event_hash: str = GENESIS_HASH

        # Domain state
        self.state_machine = ExecutionStateMachine(
            allocation_plan_id=aggregate_id
        )
        self.reports: List[ExecutionReport] = []
        self.lineage: Optional[ExecutionLineage] = None
        self.seen_exchange_execution_ids: Set[str] = set()

        # Recovery/audit metadata
        self.recovery_events_applied: int = 0

    # ------------------------------------------------------------------
    # Core reducer — apply a single event
    # ------------------------------------------------------------------

    def apply(self, event: EventEnvelope) -> None:
        """
        Pure reducer: applies an event to mutate aggregate state.

        Invariants:
          1. Terminal aggregates cannot receive state-transition events.
          2. SYSTEM audit events (recovery, snapshots) are accepted but do not
             mutate domain state — they only increment the version counter.
        """
        # Guard: reject state-transition events on terminal aggregates
        if self.state_machine.current_state in TERMINAL_STATES:
            if event.event_category in (EVENT_CATEGORY_DOMAIN, EVENT_CATEGORY_INTEGRATION):
                raise TerminalStateViolationError(
                    f"Aggregate '{self.aggregate_id}' is in terminal state "
                    f"'{self.state_machine.current_state.name}'. "
                    f"Cannot apply event '{event.event_type}'."
                )

        p = event.payload

        if event.event_type == ET_ORDER_INTENT_SUBMITTED:
            self._apply_order_intent_submitted(p)

        elif event.event_type == ET_EXECUTION_REPORT_RECEIVED:
            self._apply_execution_report_received(p)

        elif event.event_type == ET_RECONCILIATION_COMPLETED:
            self._apply_reconciliation_completed(p)

        elif event.event_type in (
            ET_EXECUTION_RECOVERY_STARTED,
            ET_EXECUTION_RECOVERY_COMPLETED,
            ET_SNAPSHOT_CREATED,
            ET_SNAPSHOT_RESTORED,
            ET_BROKER_STATE_QUERIED,
            ET_RECOVERY_GAP_DETECTED,
            ET_DUPLICATE_EVENT_REJECTED,
            ET_REPLAY_INTEGRITY_CHECK_FAILED,
        ):
            # System/audit events — accepted for lineage but no domain mutation
            self.recovery_events_applied += 1

        # Advance version and chain hash regardless of event type
        self.version = event.event_version
        self.last_event_hash = event.event_hash

    # ------------------------------------------------------------------
    # Domain event handlers
    # ------------------------------------------------------------------

    def _apply_order_intent_submitted(self, payload: dict) -> None:
        """
        Initializes lineage from the submitted OrderIntent.
        State machine: RESERVED → EXECUTING
        """
        broker_order_id = payload.get("broker_order_id")
        self.lineage = ExecutionLineage(
            allocation_plan_id=payload["allocation_plan_id"],
            execution_request_id=payload["execution_request_id"],
            broker_order_id=broker_order_id,
            execution_report_ids=[],
            reconciliation_id=None,
        )
        # Advance through APPROVED to EXECUTING (governance already validated upstream)
        if self.state_machine.current_state == ExecutionLifecycleState.RESERVED:
            self.state_machine.transition(ExecutionLifecycleState.APPROVED)
        if self.state_machine.current_state == ExecutionLifecycleState.APPROVED:
            self.state_machine.transition(ExecutionLifecycleState.EXECUTING)

    def _apply_execution_report_received(self, payload: dict) -> None:
        """
        Accumulates fill reports and advances state machine.
        Deduplicates by exchange_execution_id.
        State machine: EXECUTING → ACKNOWLEDGED | PARTIALLY_FILLED
        """
        exec_id = payload.get("exchange_execution_id")
        if exec_id and exec_id in self.seen_exchange_execution_ids:
            # Duplicate — silently skip (idempotent by design)
            return
        if exec_id:
            self.seen_exchange_execution_ids.add(exec_id)

        # Reconstruct ExecutionReport from payload
        broker_status = BrokerOrderStatus(payload["broker_status"])
        report = ExecutionReport(
            execution_report_id=payload["execution_report_id"],
            execution_request_id=payload["execution_request_id"],
            execution_session_id=payload["execution_session_id"],
            broker_order_id=payload["broker_order_id"],
            broker_status=broker_status,
            filled_qty=payload["filled_qty"],
            remaining_qty=payload["remaining_qty"],
            avg_fill_price=payload["avg_fill_price"],
            reported_at=payload["reported_at"],
            broker_latency_ms=payload["broker_latency_ms"],
            exchange_execution_id=exec_id,
            broker_event_sequence=payload.get("broker_event_sequence", 1),
            reject_reason=payload.get("reject_reason"),
        )
        self.reports.append(report)

        # Update lineage report IDs
        if self.lineage:
            new_ids = list(self.lineage.execution_report_ids) + [report.execution_report_id]
            self.lineage = ExecutionLineage(
                allocation_plan_id=self.lineage.allocation_plan_id,
                execution_request_id=self.lineage.execution_request_id,
                broker_order_id=self.lineage.broker_order_id,
                execution_report_ids=new_ids,
                reconciliation_id=self.lineage.reconciliation_id,
            )

        # State machine advancement
        sm = self.state_machine
        if sm.current_state == ExecutionLifecycleState.EXECUTING:
            sm.transition(ExecutionLifecycleState.ACKNOWLEDGED)
        elif sm.current_state == ExecutionLifecycleState.ACKNOWLEDGED:
            if report.remaining_qty > 0 and report.filled_qty > 0:
                sm.transition(ExecutionLifecycleState.PARTIALLY_FILLED)

    def _apply_reconciliation_completed(self, payload: dict) -> None:
        """
        Applies terminal reconciliation outcome.
        State machine: ACKNOWLEDGED/PARTIALLY_FILLED → FILLED | CANCELLED | REJECTED | RELEASED
        """
        reconciliation_id = payload.get("reconciliation_id")
        recon_state = payload.get("reconciliation_state", "")

        # Update lineage with reconciliation_id
        if self.lineage:
            self.lineage = ExecutionLineage(
                allocation_plan_id=self.lineage.allocation_plan_id,
                execution_request_id=self.lineage.execution_request_id,
                broker_order_id=self.lineage.broker_order_id,
                execution_report_ids=self.lineage.execution_report_ids,
                reconciliation_id=reconciliation_id,
            )

        sm = self.state_machine
        current = sm.current_state

        if recon_state in ("EXACT_FILL", "OVERFILL"):
            if current in (ExecutionLifecycleState.ACKNOWLEDGED, ExecutionLifecycleState.PARTIALLY_FILLED):
                sm.transition(ExecutionLifecycleState.FILLED)

        elif recon_state == "PARTIAL_FILL":
            if current == ExecutionLifecycleState.ACKNOWLEDGED:
                sm.transition(ExecutionLifecycleState.PARTIALLY_FILLED)

        elif recon_state == "REJECTED":
            if current in (ExecutionLifecycleState.EXECUTING, ExecutionLifecycleState.ACKNOWLEDGED):
                sm.transition(ExecutionLifecycleState.REJECTED)
            if sm.current_state == ExecutionLifecycleState.REJECTED:
                sm.transition(ExecutionLifecycleState.RELEASED)

        elif recon_state in ("CANCELLED", "NO_FILL"):
            if current in (
                ExecutionLifecycleState.EXECUTING,
                ExecutionLifecycleState.ACKNOWLEDGED,
                ExecutionLifecycleState.PARTIALLY_FILLED,
            ):
                sm.transition(ExecutionLifecycleState.CANCELLED)
            if sm.current_state == ExecutionLifecycleState.CANCELLED:
                sm.transition(ExecutionLifecycleState.RELEASED)

    # ------------------------------------------------------------------
    # Snapshot support
    # ------------------------------------------------------------------

    def to_snapshot_state(self) -> dict:
        """Serializes the aggregate's current domain state for snapshotting."""
        return {
            "aggregate_id": self.aggregate_id,
            "version": self.version,
            "last_event_hash": self.last_event_hash,
            "lifecycle_state": self.state_machine.current_state.value,
            "transition_history": self.state_machine.to_dict()["transition_history"],
            "lineage": self.lineage.to_dict() if self.lineage else None,
            "report_ids": [r.execution_report_id for r in self.reports],
            "seen_exchange_execution_ids": list(self.seen_exchange_execution_ids),
        }

    def create_snapshot(self) -> Snapshot:
        """Produces a cryptographically hashed snapshot at the current version."""
        state = self.to_snapshot_state()
        return build_snapshot(
            aggregate_id=self.aggregate_id,
            version=self.version,
            last_event_hash=self.last_event_hash,
            state=state,
        )

    @classmethod
    def restore_from_snapshot(cls, snapshot: Snapshot) -> "ExecutionAggregate":
        """
        Restores base aggregate state from a snapshot.
        Tail events must still be replayed through apply() after this.
        Verifies snapshot integrity before restoration.
        """
        if not snapshot.verify_integrity():
            raise ReplayIntegrityError(
                f"Snapshot integrity check failed for aggregate '{snapshot.aggregate_id}' "
                f"at version {snapshot.version}."
            )

        agg = cls(aggregate_id=snapshot.aggregate_id)
        state = snapshot.state

        agg.version = state["version"]
        agg.last_event_hash = state["last_event_hash"]

        # Restore state machine
        lifecycle_state = ExecutionLifecycleState(state["lifecycle_state"])
        agg.state_machine = ExecutionStateMachine.from_dict({
            "allocation_plan_id": snapshot.aggregate_id,
            "current_state": state["lifecycle_state"],
            "transition_history": state["transition_history"],
        })

        # Restore lineage
        if state["lineage"]:
            agg.lineage = ExecutionLineage.from_dict(state["lineage"])

        # Restore deduplication keys (reports are not fully reconstructed from snapshot)
        agg.seen_exchange_execution_ids = set(state.get("seen_exchange_execution_ids", []))

        return agg

    # ------------------------------------------------------------------
    # Replay from history — the authoritative reconstruction path
    # ------------------------------------------------------------------

    @classmethod
    def reconstruct_from_history(
        cls,
        events: List[EventEnvelope],
        starting_aggregate: Optional["ExecutionAggregate"] = None,
        starting_version: int = 0,
        starting_hash: str = GENESIS_HASH,
    ) -> "ExecutionAggregate":
        """
        Pure deterministic reducer: replays events sequentially with full validation.

        Validation checks before each apply():
          1. event.event_version == previous_version + 1  (no gaps)
          2. event.previous_event_hash == previous_event_hash  (chain continuity)
          3. event.aggregate_id consistency
          4. event.aggregate_type == AGGREGATE_TYPE_EXECUTION

        Raises ReplayIntegrityError on any violation.
        """
        if not events:
            if starting_aggregate:
                return starting_aggregate
            raise ValueError("Cannot reconstruct from empty event list with no starting aggregate.")

        agg = starting_aggregate or cls(aggregate_id=events[0].aggregate_id)
        prev_version = starting_version
        prev_hash = starting_hash

        for event in events:
            # --- Validation gate ---
            if event.aggregate_id != agg.aggregate_id:
                raise ReplayIntegrityError(
                    f"aggregate_id mismatch: expected '{agg.aggregate_id}', "
                    f"got '{event.aggregate_id}' at event_version {event.event_version}."
                )
            if event.aggregate_type != AGGREGATE_TYPE_EXECUTION:
                raise ReplayIntegrityError(
                    f"aggregate_type mismatch: expected '{AGGREGATE_TYPE_EXECUTION}', "
                    f"got '{event.aggregate_type}' at event_version {event.event_version}."
                )
            if event.event_version != prev_version + 1:
                raise ReplayIntegrityError(
                    f"Version sequence gap for aggregate '{agg.aggregate_id}': "
                    f"expected {prev_version + 1}, got {event.event_version}."
                )
            if event.previous_event_hash != prev_hash:
                raise ReplayIntegrityError(
                    f"Hash chain broken for aggregate '{agg.aggregate_id}' "
                    f"at event_version {event.event_version}: "
                    f"expected previous_hash '{prev_hash[:16]}...', "
                    f"got '{event.previous_event_hash[:16]}...'."
                )

            agg.apply(event)
            prev_version = event.event_version
            prev_hash = event.event_hash

        return agg

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        state = self.state_machine.current_state.name
        terminal = state in {s.name for s in TERMINAL_STATES}
        return (
            f"<ExecutionAggregate id={self.aggregate_id!r} "
            f"version={self.version} state={state} "
            f"terminal={terminal} reports={len(self.reports)}>"
        )
