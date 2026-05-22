"""
recovery_manager.py — Phase 26: Event-Driven Crash Recovery

Recovery is NOT imperative state mutation. Recovery is an event-emission process.

All discovered gaps are expressed as standard EventEnvelopes that flow through
the normal ExecutionAggregate.apply() reducer. No state is mutated directly.

Recovery invariants:
  - reconstruct_from_history() is called before any recovery action
  - broker_adapter.query_order() is called to detect missed callbacks
  - discovered gaps emit ExecutionReportReceived INTEGRATION events
  - all recovery actions are audited via SYSTEM event emission
  - terminal aggregates are never touched (resurrection prevention)
  - verify_log_integrity() runs SHA-256 chain check on every restored stream
"""

import sqlite3
import uuid
from typing import List, Optional, Tuple

from backend.app.core.execution.event_store import (
    EventStore,
    EventEnvelope,
    build_event,
    compute_hash,
    canonical_serialize,
    AGGREGATE_TYPE_EXECUTION,
    EVENT_CATEGORY_DOMAIN,
    EVENT_CATEGORY_INTEGRATION,
    EVENT_CATEGORY_SYSTEM,
    GENESIS_HASH,
)
from backend.app.core.execution.execution_aggregate import (
    ExecutionAggregate,
    TERMINAL_STATES,
    ET_EXECUTION_RECOVERY_STARTED,
    ET_EXECUTION_RECOVERY_COMPLETED,
    ET_BROKER_STATE_QUERIED,
    ET_RECOVERY_GAP_DETECTED,
    ET_DUPLICATE_EVENT_REJECTED,
    ET_SNAPSHOT_RESTORED,
    ET_REPLAY_INTEGRITY_CHECK_FAILED,
    ET_EXECUTION_REPORT_RECEIVED,
    ReplayIntegrityError,
)
from backend.app.core.execution.execution_state_machine import ExecutionLifecycleState
from backend.app.core.execution.broker_adapter import BrokerAdapter, BrokerOrderStatus


# ---------------------------------------------------------------------------
# Recovery result
# ---------------------------------------------------------------------------

class RecoveryResult:
    """Summary of a single aggregate's recovery outcome."""
    def __init__(self, aggregate_id: str):
        self.aggregate_id = aggregate_id
        self.recovered: bool = False
        self.gaps_found: int = 0
        self.events_emitted: int = 0
        self.final_state: Optional[str] = None
        self.integrity_ok: bool = True
        self.error: Optional[str] = None

    def __repr__(self) -> str:
        return (
            f"<RecoveryResult id={self.aggregate_id!r} "
            f"recovered={self.recovered} gaps={self.gaps_found} "
            f"state={self.final_state!r} integrity={self.integrity_ok}>"
        )


# ---------------------------------------------------------------------------
# RecoveryManager
# ---------------------------------------------------------------------------

class RecoveryManager:
    """
    Event-driven crash recovery orchestrator.

    On system restart, scans for non-terminal execution aggregates,
    reconstructs their state from the event store, queries the broker
    for any callbacks missed during downtime, and emits recovery events
    through the normal apply() reducer pipeline.

    Never bypasses ExecutionAggregate.apply(). Never mutates state directly.
    """

    def __init__(self, event_store: EventStore, broker_adapter: Optional[BrokerAdapter] = None):
        self.event_store = event_store
        self.broker_adapter = broker_adapter

    # ------------------------------------------------------------------
    # Primary recovery entry point
    # ------------------------------------------------------------------

    def recover_active_aggregates(self) -> List[RecoveryResult]:
        """
        Finds all non-terminal execution aggregates and attempts recovery.
        Returns a list of RecoveryResult summaries (one per aggregate).
        """
        active_aggregate_ids = self._scan_non_terminal_aggregates()
        results = []

        for aggregate_id in active_aggregate_ids:
            result = RecoveryResult(aggregate_id=aggregate_id)
            try:
                self._recover_single(aggregate_id, result)
            except Exception as e:
                result.error = str(e)
                result.recovered = False
                # Emit integrity failure event if we can
                try:
                    self._emit_system_event(
                        event_type=ET_REPLAY_INTEGRITY_CHECK_FAILED,
                        aggregate_id=aggregate_id,
                        payload={"error": str(e)},
                        correlation_id=str(uuid.uuid4()),
                        causation_id=str(uuid.uuid4()),
                        next_version=self.event_store.get_latest_version(aggregate_id) + 1,
                        prev_hash=self.event_store.get_latest_event_hash(aggregate_id),
                    )
                    result.integrity_ok = False
                except Exception:
                    pass
            results.append(result)

        return results

    def _recover_single(self, aggregate_id: str, result: RecoveryResult) -> None:
        """Full recovery pipeline for one aggregate."""
        es = self.event_store
        correlation_id = str(uuid.uuid4())

        # 1. Verify hash chain integrity first
        integrity_ok, integrity_error = self.verify_log_integrity(aggregate_id)
        if not integrity_ok:
            result.integrity_ok = False
            next_ver = es.get_latest_version(aggregate_id) + 1
            prev_hash = es.get_latest_event_hash(aggregate_id)
            self._emit_system_event(
                ET_REPLAY_INTEGRITY_CHECK_FAILED, aggregate_id,
                {"error": integrity_error},
                correlation_id, str(uuid.uuid4()), next_ver, prev_hash,
            )
            result.error = integrity_error
            return

        # 2. Reconstruct aggregate from snapshot + tail events
        snapshot = es.get_latest_snapshot(aggregate_id)
        from_version = 0
        starting_agg = None

        if snapshot:
            starting_agg = ExecutionAggregate.restore_from_snapshot(snapshot)
            from_version = snapshot.version
            # Emit SnapshotRestored audit event
            next_ver = es.get_latest_version(aggregate_id) + 1
            prev_hash = es.get_latest_event_hash(aggregate_id)
            snap_evt = self._emit_system_event(
                ET_SNAPSHOT_RESTORED, aggregate_id,
                {"snapshot_id": snapshot.snapshot_id, "version": snapshot.version},
                correlation_id, str(uuid.uuid4()), next_ver, prev_hash,
            )

        tail_events = es.get_events(aggregate_id, from_version=from_version)
        agg = ExecutionAggregate.reconstruct_from_history(
            events=tail_events,
            starting_aggregate=starting_agg,
            starting_version=from_version,
            starting_hash=snapshot.last_event_hash if snapshot else GENESIS_HASH,
        )

        # 3. Skip if already terminal
        if agg.state_machine.current_state in TERMINAL_STATES:
            result.recovered = True
            result.final_state = agg.state_machine.current_state.name
            return

        # 4. Emit RecoveryStarted
        next_ver = es.get_latest_version(aggregate_id) + 1
        prev_hash = es.get_latest_event_hash(aggregate_id)
        started_evt = self._emit_system_event(
            ET_EXECUTION_RECOVERY_STARTED, aggregate_id,
            {"reconstructed_state": agg.state_machine.current_state.name,
             "version_at_recovery": agg.version},
            correlation_id, str(uuid.uuid4()), next_ver, prev_hash,
        )
        agg.apply(started_evt)

        # 5. If we have a broker adapter, query for missed callbacks
        gaps_found = 0
        if self.broker_adapter and agg.lineage and agg.lineage.broker_order_id:
            broker_order_id = agg.lineage.broker_order_id

            # Emit BrokerStateQueried audit
            next_ver = es.get_latest_version(aggregate_id) + 1
            prev_hash = es.get_latest_event_hash(aggregate_id)
            queried_evt = self._emit_system_event(
                ET_BROKER_STATE_QUERIED, aggregate_id,
                {"broker_order_id": broker_order_id},
                correlation_id, started_evt.event_id, next_ver, prev_hash,
            )
            agg.apply(queried_evt)

            try:
                broker_report = self.broker_adapter.query_order(broker_order_id)

                # Check if this report's exchange_execution_id is already known
                ex_id = broker_report.exchange_execution_id
                already_seen = ex_id in agg.seen_exchange_execution_ids if ex_id else False

                if already_seen:
                    # Duplicate — emit DuplicateEventRejected
                    next_ver = es.get_latest_version(aggregate_id) + 1
                    prev_hash = es.get_latest_event_hash(aggregate_id)
                    dup_evt = self._emit_system_event(
                        ET_DUPLICATE_EVENT_REJECTED, aggregate_id,
                        {"exchange_execution_id": ex_id, "broker_order_id": broker_order_id},
                        correlation_id, queried_evt.event_id, next_ver, prev_hash,
                    )
                    agg.apply(dup_evt)
                else:
                    # Gap detected — emit RecoveryGapDetected, then the actual report event
                    gaps_found += 1

                    next_ver = es.get_latest_version(aggregate_id) + 1
                    prev_hash = es.get_latest_event_hash(aggregate_id)
                    gap_evt = self._emit_system_event(
                        ET_RECOVERY_GAP_DETECTED, aggregate_id,
                        {"broker_order_id": broker_order_id,
                         "broker_status": broker_report.broker_status.value},
                        correlation_id, queried_evt.event_id, next_ver, prev_hash,
                    )
                    agg.apply(gap_evt)

                    # Emit the actual ExecutionReportReceived INTEGRATION event
                    # This flows through the normal reducer — no direct state mutation
                    report_payload = broker_report.to_dict()
                    report_payload.pop("schema_version", None)

                    next_ver = es.get_latest_version(aggregate_id) + 1
                    prev_hash = es.get_latest_event_hash(aggregate_id)

                    idempotency_key = f"recovery_{broker_order_id}_{ex_id or 'noid'}"
                    report_evt = build_event(
                        event_type=ET_EXECUTION_REPORT_RECEIVED,
                        event_category=EVENT_CATEGORY_INTEGRATION,
                        aggregate_type=AGGREGATE_TYPE_EXECUTION,
                        aggregate_id=aggregate_id,
                        event_version=next_ver,
                        payload=report_payload,
                        previous_event_hash=prev_hash,
                        correlation_id=correlation_id,
                        causation_id=gap_evt.event_id,
                        schema_version="execution_report_v1",
                        idempotency_key=idempotency_key,
                    )
                    self.event_store.save_events(aggregate_id, [report_evt])
                    agg.apply(report_evt)

            except Exception as broker_err:
                # Non-fatal: broker unavailable during recovery
                next_ver = es.get_latest_version(aggregate_id) + 1
                prev_hash = es.get_latest_event_hash(aggregate_id)
                self._emit_system_event(
                    ET_REPLAY_INTEGRITY_CHECK_FAILED, aggregate_id,
                    {"broker_query_error": str(broker_err)},
                    correlation_id, queried_evt.event_id, next_ver, prev_hash,
                )

        # 6. Emit RecoveryCompleted
        next_ver = es.get_latest_version(aggregate_id) + 1
        prev_hash = es.get_latest_event_hash(aggregate_id)
        completed_evt = self._emit_system_event(
            ET_EXECUTION_RECOVERY_COMPLETED, aggregate_id,
            {"final_state": agg.state_machine.current_state.name,
             "gaps_found": gaps_found,
             "events_emitted": next_ver - agg.version},
            correlation_id, started_evt.event_id, next_ver, prev_hash,
        )
        agg.apply(completed_evt)

        result.recovered = True
        result.gaps_found = gaps_found
        result.events_emitted = next_ver - agg.version + 1
        result.final_state = agg.state_machine.current_state.name

    # ------------------------------------------------------------------
    # Non-terminal aggregate scanner
    # ------------------------------------------------------------------

    def _scan_non_terminal_aggregates(self) -> List[str]:
        """
        Returns aggregate_ids whose latest lifecycle state is non-terminal.
        Reads the last known lifecycle_state from snapshots or event payloads.
        """
        terminal_names = {s.value for s in TERMINAL_STATES}
        conn = self.event_store._conn
        cur = conn.cursor()

        # Collect all distinct aggregate_ids from events table
        cur.execute(
            "SELECT DISTINCT aggregate_id FROM events WHERE aggregate_type = ?",
            (AGGREGATE_TYPE_EXECUTION,)
        )
        all_ids = [row[0] for row in cur.fetchall()]

        non_terminal = []
        for agg_id in all_ids:
            # Fast-path: check snapshot lifecycle_state first
            snapshot = self.event_store.get_latest_snapshot(agg_id)
            if snapshot:
                snap_state = snapshot.state.get("lifecycle_state", "")
                if snap_state in terminal_names:
                    continue

            # Reconstruct to get actual current state
            try:
                from_version = snapshot.version if snapshot else 0
                starting_agg = ExecutionAggregate.restore_from_snapshot(snapshot) if snapshot else None
                tail = self.event_store.get_events(agg_id, from_version=from_version)
                if not tail and not starting_agg:
                    continue
                agg = ExecutionAggregate.reconstruct_from_history(
                    tail,
                    starting_aggregate=starting_agg,
                    starting_version=from_version,
                    starting_hash=snapshot.last_event_hash if snapshot else GENESIS_HASH,
                )
                if agg.state_machine.current_state not in TERMINAL_STATES:
                    non_terminal.append(agg_id)
            except Exception:
                # Treat reconstruction failures as needing recovery
                non_terminal.append(agg_id)

        return non_terminal

    # ------------------------------------------------------------------
    # Cryptographic hash chain integrity verifier
    # ------------------------------------------------------------------

    def verify_log_integrity(self, aggregate_id: str) -> Tuple[bool, Optional[str]]:
        """
        Verifies the SHA-256 hash chain of the full event stream for an aggregate.

        Checks:
          1. event_version is strictly sequential starting from 1
          2. event.previous_event_hash matches the preceding event's event_hash
          3. event.event_hash is reproducible from event content fields

        Returns (True, None) on success, (False, error_message) on failure.
        """
        events = self.event_store.get_events(aggregate_id, from_version=0)
        if not events:
            return True, None

        prev_hash = GENESIS_HASH
        expected_version = 1

        for event in events:
            # Version sequence check
            if event.event_version != expected_version:
                return False, (
                    f"Version gap at aggregate '{aggregate_id}': "
                    f"expected {expected_version}, found {event.event_version}."
                )

            # Previous hash continuity check
            if event.previous_event_hash != prev_hash:
                return False, (
                    f"Hash chain broken at aggregate '{aggregate_id}' "
                    f"event_version {event.event_version}: "
                    f"previous_event_hash mismatch."
                )

            # Recompute event_hash and verify it matches stored value
            hash_content = canonical_serialize({
                "event_id": event.event_id,
                "event_type": event.event_type,
                "event_category": event.event_category,
                "schema_version": event.schema_version,
                "occurred_at": event.occurred_at,
                "aggregate_type": event.aggregate_type,
                "aggregate_id": event.aggregate_id,
                "event_version": event.event_version,
                "causation_id": event.causation_id,
                "correlation_id": event.correlation_id,
                "idempotency_key": event.idempotency_key,
                "payload": event.payload,
            }) + prev_hash

            recomputed_hash = compute_hash(hash_content)
            if recomputed_hash != event.event_hash:
                return False, (
                    f"event_hash tampered at aggregate '{aggregate_id}' "
                    f"event_version {event.event_version}."
                )

            prev_hash = event.event_hash
            expected_version += 1

        return True, None

    # ------------------------------------------------------------------
    # Internal system event helper
    # ------------------------------------------------------------------

    def _emit_system_event(
        self,
        event_type: str,
        aggregate_id: str,
        payload: dict,
        correlation_id: str,
        causation_id: str,
        next_version: int,
        prev_hash: str,
    ) -> EventEnvelope:
        """Builds, persists, and returns a SYSTEM audit event."""
        evt = build_event(
            event_type=event_type,
            event_category=EVENT_CATEGORY_SYSTEM,
            aggregate_type=AGGREGATE_TYPE_EXECUTION,
            aggregate_id=aggregate_id,
            event_version=next_version,
            payload=payload,
            previous_event_hash=prev_hash,
            correlation_id=correlation_id,
            causation_id=causation_id,
            schema_version="system_v1",
        )
        self.event_store.save_events(aggregate_id, [evt])
        return evt
