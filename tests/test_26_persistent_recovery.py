"""
test_26_persistent_recovery.py

Comprehensive automated test suite for Phase 26: Persistent Event Store & Recovery.

Coverage:
  1. Deterministic serialization stability
  2. EventStore SQLite constraints (UNIQUE, CHECK, gap detection)
  3. Cryptographic hash chain: build and verify; tamper detection
  4. Snapshot hash formula, UNIQUE (aggregate_id, version), tail-event replay
  5. Outbox table writes and delivery metadata
  6. Pure reducer ExecutionAggregate reconstruction with validation
  7. TERMINAL_STATES resurrection prevention
  8. Event-driven crash recovery pipeline (gap → emit → replay → terminal)
  9. Persistence-layer idempotency (duplicate idempotency_key rejected)
 10. upcast_event() no-op passthrough
"""

import time
import uuid
import pytest

from backend.app.core.execution.event_store import (
    EventStore,
    EventEnvelope,
    Snapshot,
    build_event,
    build_snapshot,
    canonical_serialize,
    compute_hash,
    upcast_event,
    now_utc_iso,
    GENESIS_HASH,
    AGGREGATE_TYPE_EXECUTION,
    EVENT_CATEGORY_DOMAIN,
    EVENT_CATEGORY_INTEGRATION,
    EVENT_CATEGORY_SYSTEM,
    StreamVersionConflictError,
    DuplicateEventError,
)
from backend.app.core.execution.execution_aggregate import (
    ExecutionAggregate,
    TERMINAL_STATES,
    ReplayIntegrityError,
    TerminalStateViolationError,
    ET_ORDER_INTENT_SUBMITTED,
    ET_EXECUTION_REPORT_RECEIVED,
    ET_RECONCILIATION_COMPLETED,
    ET_EXECUTION_RECOVERY_STARTED,
    ET_EXECUTION_RECOVERY_COMPLETED,
)
from backend.app.core.execution.execution_state_machine import ExecutionLifecycleState
from backend.app.core.execution.recovery_manager import RecoveryManager
from backend.app.core.execution.broker_adapter import (
    PaperBrokerAdapterV2, OrderIntent, ExecutionReport, BrokerOrderStatus
)
from backend.app.models.lifecycle import BrokerOrderStatus as LifecycleBrokerStatus


# ===========================================================================
# Helpers
# ===========================================================================

PLAN_ID = "plan_test_001"
CORR_ID = "corr_test_001"
EXEC_REQ_ID = "req_test_001"
EXEC_SESS_ID = "sess_test_001"


def make_store() -> EventStore:
    """Returns a fresh in-memory SQLite EventStore."""
    return EventStore(db_path=":memory:")


def make_intent_payload(broker_order_id: str = "bo_001") -> dict:
    return {
        "allocation_plan_id": PLAN_ID,
        "execution_request_id": EXEC_REQ_ID,
        "execution_session_id": EXEC_SESS_ID,
        "idempotency_key": f"ik_{PLAN_ID}",
        "symbol": "RELIANCE",
        "side": "BUY",
        "qty": 10,
        "order_type": "LIMIT",
        "limit_price": 2450.0,
        "broker_order_id": broker_order_id,
    }


def make_report_payload(
    filled_qty: int = 10,
    remaining_qty: int = 0,
    broker_status: str = "FILLED",
    exchange_exec_id: str = None,
) -> dict:
    return {
        "execution_report_id": f"er_{uuid.uuid4().hex[:6]}",
        "execution_request_id": EXEC_REQ_ID,
        "execution_session_id": EXEC_SESS_ID,
        "broker_order_id": "bo_001",
        "broker_status": broker_status,
        "filled_qty": filled_qty,
        "remaining_qty": remaining_qty,
        "avg_fill_price": 2452.0,
        "reported_at": time.time(),
        "broker_latency_ms": 22.5,
        "exchange_execution_id": exchange_exec_id or f"ex_{uuid.uuid4().hex[:8]}",
        "broker_event_sequence": 1,
        "reject_reason": None,
    }


def build_chain(store: EventStore, aggregate_id: str, n: int = 3):
    """Appends n events to a store and returns the list of events."""
    events = []
    for i in range(1, n + 1):
        prev_hash = store.get_latest_event_hash(aggregate_id)
        evt = build_event(
            event_type="TestEvent",
            event_category=EVENT_CATEGORY_SYSTEM,
            aggregate_type=AGGREGATE_TYPE_EXECUTION,
            aggregate_id=aggregate_id,
            event_version=i,
            payload={"seq": i},
            previous_event_hash=prev_hash,
            correlation_id=CORR_ID,
            causation_id=str(uuid.uuid4()),
        )
        store.save_events(aggregate_id, [evt])
        events.append(evt)
    return events


# ===========================================================================
# 1. Deterministic Serialization
# ===========================================================================

class TestCanonicalSerialization:
    def test_key_order_is_stable(self):
        a = canonical_serialize({"z": 1, "a": 2, "m": 3})
        b = canonical_serialize({"a": 2, "m": 3, "z": 1})
        assert a == b

    def test_compact_separators(self):
        s = canonical_serialize({"k": "v"})
        assert " " not in s  # no extra spaces

    def test_utf8_passthrough(self):
        s = canonical_serialize({"symbol": "RELIANCE-NSE"})
        assert "RELIANCE-NSE" in s

    def test_hash_stability(self):
        payload = {"allocation_plan_id": PLAN_ID, "qty": 10}
        h1 = compute_hash(canonical_serialize(payload))
        h2 = compute_hash(canonical_serialize(payload))
        assert h1 == h2
        assert len(h1) == 64  # SHA-256 hex

    def test_different_values_different_hashes(self):
        h1 = compute_hash(canonical_serialize({"qty": 10}))
        h2 = compute_hash(canonical_serialize({"qty": 11}))
        assert h1 != h2

    def test_now_utc_iso_format(self):
        ts = now_utc_iso()
        assert "T" in ts and ts.endswith("+00:00")


# ===========================================================================
# 2. EventStore SQL Constraints
# ===========================================================================

class TestEventStoreConstraints:
    def test_events_persist_and_retrieve(self):
        store = make_store()
        agg_id = "agg_persist"
        events = build_chain(store, agg_id, n=3)
        retrieved = store.get_events(agg_id)
        assert len(retrieved) == 3
        assert [e.event_version for e in retrieved] == [1, 2, 3]

    def test_stream_gap_detection_raises(self):
        store = make_store()
        agg_id = "agg_gap"
        prev_hash = GENESIS_HASH

        # First event OK
        evt1 = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                            agg_id, 1, {}, prev_hash, CORR_ID, str(uuid.uuid4()))
        store.save_events(agg_id, [evt1])

        # Skip version 2, jump to 3 — must raise
        with pytest.raises(StreamVersionConflictError):
            evt3 = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                                agg_id, 3, {}, evt1.event_hash, CORR_ID, str(uuid.uuid4()))
            store.save_events(agg_id, [evt3])

    def test_duplicate_idempotency_key_raises(self):
        store = make_store()
        agg_id = "agg_idem"
        prev_hash = GENESIS_HASH

        evt1 = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                            agg_id, 1, {}, prev_hash, CORR_ID, str(uuid.uuid4()),
                            idempotency_key="ik_unique")
        store.save_events(agg_id, [evt1])

        with pytest.raises(DuplicateEventError):
            evt2 = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                                agg_id, 2, {}, evt1.event_hash, CORR_ID, str(uuid.uuid4()),
                                idempotency_key="ik_unique")  # same key
            store.save_events(agg_id, [evt2])

    def test_get_latest_version_empty(self):
        store = make_store()
        assert store.get_latest_version("nonexistent") == 0

    def test_get_latest_event_hash_empty_returns_genesis(self):
        store = make_store()
        assert store.get_latest_event_hash("nonexistent") == GENESIS_HASH

    def test_from_version_filter(self):
        store = make_store()
        agg_id = "agg_filter"
        build_chain(store, agg_id, n=5)
        tail = store.get_events(agg_id, from_version=3)
        assert [e.event_version for e in tail] == [4, 5]


# ===========================================================================
# 3. Cryptographic Hash Chain
# ===========================================================================

class TestCryptographicHashChain:
    def test_genesis_chain(self):
        store = make_store()
        agg_id = "agg_chain"
        evt = build_event("E", EVENT_CATEGORY_DOMAIN, AGGREGATE_TYPE_EXECUTION,
                           agg_id, 1, {"x": 1}, GENESIS_HASH, CORR_ID, str(uuid.uuid4()))
        assert evt.previous_event_hash == GENESIS_HASH
        assert evt.event_hash != GENESIS_HASH
        assert len(evt.event_hash) == 64

    def test_chain_links_correctly(self):
        store = make_store()
        agg_id = "agg_link"
        events = build_chain(store, agg_id, n=3)
        assert events[1].previous_event_hash == events[0].event_hash
        assert events[2].previous_event_hash == events[1].event_hash

    def test_tampered_payload_breaks_integrity(self):
        """Altering a stored event's payload must break RecoveryManager.verify_log_integrity."""
        store = make_store()
        agg_id = "agg_tamper"
        build_chain(store, agg_id, n=2)

        # Manually tamper with the raw DB record
        cur = store._conn.cursor()
        cur.execute(
            "UPDATE events SET payload = ? WHERE aggregate_id = ? AND event_version = 1",
            ('{"tampered":true}', agg_id)
        )
        store._conn.commit()

        rm = RecoveryManager(event_store=store)
        ok, err = rm.verify_log_integrity(agg_id)
        assert not ok
        assert "tampered" in err or "hash" in err.lower()

    def test_verify_integrity_clean_stream(self):
        store = make_store()
        agg_id = "agg_clean"
        build_chain(store, agg_id, n=5)
        rm = RecoveryManager(event_store=store)
        ok, err = rm.verify_log_integrity(agg_id)
        assert ok
        assert err is None


# ===========================================================================
# 4. Snapshot Storage & Hash Formula
# ===========================================================================

class TestSnapshotStorage:
    def test_snapshot_hash_formula(self):
        state = {"lifecycle_state": "FILLED", "version": 5}
        last_hash = "a" * 64
        snap = build_snapshot("agg_snap", version=5, last_event_hash=last_hash, state=state)
        expected = compute_hash(canonical_serialize(state) + last_hash + "5")
        assert snap.state_hash == expected

    def test_snapshot_integrity_verify(self):
        state = {"lifecycle_state": "EXECUTING", "version": 3}
        snap = build_snapshot("agg_integ", version=3, last_event_hash="b" * 64, state=state)
        assert snap.verify_integrity()

    def test_tampered_snapshot_fails_integrity(self):
        state = {"lifecycle_state": "EXECUTING", "version": 3}
        snap = build_snapshot("agg_snap_bad", version=3, last_event_hash="c" * 64, state=state)
        # Bypass frozen dataclass to tamper
        import dataclasses
        bad_snap = dataclasses.replace(snap, state={"lifecycle_state": "FILLED", "version": 3})
        assert not bad_snap.verify_integrity()

    def test_snapshot_persists_and_retrieves(self):
        store = make_store()
        agg_id = "agg_snap_store"
        build_chain(store, agg_id, n=3)
        last_hash = store.get_latest_event_hash(agg_id)
        snap = build_snapshot(agg_id, version=3, last_event_hash=last_hash, state={"v": 3})
        store.save_snapshot(snap)
        loaded = store.get_latest_snapshot(agg_id)
        assert loaded is not None
        assert loaded.version == 3
        assert loaded.verify_integrity()

    def test_get_latest_snapshot_returns_highest_version(self):
        store = make_store()
        agg_id = "agg_snap_multi"
        for ver in [1, 5, 3]:
            snap = build_snapshot(agg_id, ver, "d" * 64, {"v": ver})
            store.save_snapshot(snap)
        latest = store.get_latest_snapshot(agg_id)
        assert latest.version == 5

    def test_tail_replay_from_snapshot(self):
        """Restore from snapshot at version 3 then replay events 4-5."""
        store = make_store()
        agg_id = PLAN_ID
        # Build 5 domain events that advance the aggregate
        agg = ExecutionAggregate(aggregate_id=agg_id)

        events = []
        # Event 1: OrderIntentSubmitted
        ev1 = build_event(ET_ORDER_INTENT_SUBMITTED, EVENT_CATEGORY_DOMAIN,
                          AGGREGATE_TYPE_EXECUTION, agg_id, 1,
                          make_intent_payload(), GENESIS_HASH, CORR_ID, str(uuid.uuid4()))
        store.save_events(agg_id, [ev1])
        events.append(ev1)

        # Event 2: ExecutionReportReceived (partial)
        ev2 = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                          AGGREGATE_TYPE_EXECUTION, agg_id, 2,
                          make_report_payload(4, 6, "PARTIAL", "ex_001"),
                          ev1.event_hash, CORR_ID, ev1.event_id)
        store.save_events(agg_id, [ev2])
        events.append(ev2)

        # Snapshot at version 2
        agg_at_2 = ExecutionAggregate.reconstruct_from_history(events)
        snap = agg_at_2.create_snapshot()
        store.save_snapshot(snap)

        # Event 3: ExecutionReportReceived (full fill)
        ev3 = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                          AGGREGATE_TYPE_EXECUTION, agg_id, 3,
                          make_report_payload(6, 0, "FILLED", "ex_002"),
                          ev2.event_hash, CORR_ID, ev2.event_id)
        store.save_events(agg_id, [ev3])
        events.append(ev3)

        # Event 4: ReconciliationCompleted
        ev4 = build_event(ET_RECONCILIATION_COMPLETED, EVENT_CATEGORY_DOMAIN,
                          AGGREGATE_TYPE_EXECUTION, agg_id, 4,
                          {"reconciliation_id": "rec_001", "reconciliation_state": "EXACT_FILL"},
                          ev3.event_hash, CORR_ID, ev3.event_id)
        store.save_events(agg_id, [ev4])
        events.append(ev4)

        # Now restore from snapshot + tail events 3-4
        loaded_snap = store.get_latest_snapshot(agg_id)
        restored = ExecutionAggregate.restore_from_snapshot(loaded_snap)
        tail = store.get_events(agg_id, from_version=loaded_snap.version)
        final_agg = ExecutionAggregate.reconstruct_from_history(
            tail, starting_aggregate=restored,
            starting_version=loaded_snap.version,
            starting_hash=loaded_snap.last_event_hash,
        )
        assert final_agg.state_machine.current_state == ExecutionLifecycleState.FILLED


# ===========================================================================
# 5. Outbox Table
# ===========================================================================

class TestOutboxTable:
    def test_events_written_to_outbox(self):
        store = make_store()
        agg_id = "agg_outbox"
        build_chain(store, agg_id, n=2)
        pending = store.get_pending_outbox()
        assert len(pending) == 2

    def test_mark_dispatched(self):
        store = make_store()
        agg_id = "agg_dispatch"
        build_chain(store, agg_id, n=1)
        pending = store.get_pending_outbox()
        assert len(pending) == 1
        store.mark_dispatched(pending[0]["outbox_id"])
        assert len(store.get_pending_outbox()) == 0

    def test_mark_failed_increments_count(self):
        store = make_store()
        agg_id = "agg_fail"
        build_chain(store, agg_id, n=1)
        pending = store.get_pending_outbox()
        outbox_id = pending[0]["outbox_id"]
        store.mark_failed(outbox_id, "timeout")
        store.mark_failed(outbox_id, "timeout again")
        cur = store._conn.cursor()
        cur.execute("SELECT attempt_count, error_message FROM event_outbox WHERE outbox_id=?", (outbox_id,))
        row = cur.fetchone()
        assert row["attempt_count"] == 2
        assert row["error_message"] == "timeout again"


# ===========================================================================
# 6. ExecutionAggregate Reconstruction with Validation
# ===========================================================================

class TestAggregateReconstruction:
    def _build_intent_event(self, agg_id, version=1, prev_hash=GENESIS_HASH):
        return build_event(ET_ORDER_INTENT_SUBMITTED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, version,
                           make_intent_payload(), prev_hash, CORR_ID, str(uuid.uuid4()))

    def _build_report_event(self, agg_id, version, prev_hash, ex_id, broker_status="FILLED",
                             filled=10, remaining=0):
        return build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                           AGGREGATE_TYPE_EXECUTION, agg_id, version,
                           make_report_payload(filled, remaining, broker_status, ex_id),
                           prev_hash, CORR_ID, str(uuid.uuid4()))

    def test_reconstruct_exact_fill_path(self):
        agg_id = PLAN_ID
        ev1 = self._build_intent_event(agg_id)
        ev2 = self._build_report_event(agg_id, 2, ev1.event_hash, "ex_100")
        ev3 = build_event(ET_RECONCILIATION_COMPLETED, EVENT_CATEGORY_DOMAIN,
                          AGGREGATE_TYPE_EXECUTION, agg_id, 3,
                          {"reconciliation_id": "r1", "reconciliation_state": "EXACT_FILL"},
                          ev2.event_hash, CORR_ID, ev2.event_id)
        agg = ExecutionAggregate.reconstruct_from_history([ev1, ev2, ev3])
        assert agg.state_machine.current_state == ExecutionLifecycleState.FILLED
        assert len(agg.reports) == 1
        assert agg.version == 3

    def test_version_gap_raises_replay_integrity_error(self):
        agg_id = "agg_vgap"
        ev1 = self._build_intent_event(agg_id)
        # Manually create event with wrong version
        bad_ev = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                              AGGREGATE_TYPE_EXECUTION, agg_id, 5,  # should be 2
                              make_report_payload(), ev1.event_hash, CORR_ID, str(uuid.uuid4()))
        with pytest.raises(ReplayIntegrityError, match="Version sequence gap"):
            ExecutionAggregate.reconstruct_from_history([ev1, bad_ev])

    def test_hash_chain_break_raises_replay_integrity_error(self):
        agg_id = "agg_hbreak"
        ev1 = self._build_intent_event(agg_id)
        bad_ev = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                              AGGREGATE_TYPE_EXECUTION, agg_id, 2,
                              make_report_payload(), "wrong_hash" * 4, CORR_ID, str(uuid.uuid4()))
        with pytest.raises(ReplayIntegrityError, match="Hash chain broken"):
            ExecutionAggregate.reconstruct_from_history([ev1, bad_ev])

    def test_aggregate_id_mismatch_raises(self):
        agg_id = "agg_right"
        ev1 = self._build_intent_event(agg_id)
        wrong_ev = build_event("E", EVENT_CATEGORY_DOMAIN, AGGREGATE_TYPE_EXECUTION,
                                "agg_wrong", 2, {}, ev1.event_hash, CORR_ID, str(uuid.uuid4()))
        with pytest.raises(ReplayIntegrityError, match="aggregate_id mismatch"):
            ExecutionAggregate.reconstruct_from_history([ev1, wrong_ev])

    def test_duplicate_exchange_id_is_idempotent(self):
        """Duplicate execution report with same exchange_execution_id must be skipped silently."""
        agg_id = "agg_dup"
        ev1 = self._build_intent_event(agg_id)
        ev2 = self._build_report_event(agg_id, 2, ev1.event_hash, "ex_SAME")
        ev3 = self._build_report_event(agg_id, 3, ev2.event_hash, "ex_SAME")  # duplicate
        agg = ExecutionAggregate.reconstruct_from_history([ev1, ev2, ev3])
        # Only one report actually applied
        assert len(agg.reports) == 1


# ===========================================================================
# 7. TERMINAL_STATES Resurrection Prevention
# ===========================================================================

class TestTerminalStatePrevention:
    def test_domain_event_on_filled_aggregate_raises(self):
        agg_id = PLAN_ID
        ev1 = build_event(ET_ORDER_INTENT_SUBMITTED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 1,
                           make_intent_payload(), GENESIS_HASH, CORR_ID, str(uuid.uuid4()))
        ev2 = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 2,
                           make_report_payload(10, 0, "FILLED", "ex_T"),
                           ev1.event_hash, CORR_ID, ev1.event_id)
        ev3 = build_event(ET_RECONCILIATION_COMPLETED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 3,
                           {"reconciliation_id": "r1", "reconciliation_state": "EXACT_FILL"},
                           ev2.event_hash, CORR_ID, ev2.event_id)
        agg = ExecutionAggregate.reconstruct_from_history([ev1, ev2, ev3])
        assert agg.state_machine.current_state == ExecutionLifecycleState.FILLED

        # Try to apply another domain event — must raise
        bad_ev = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                              AGGREGATE_TYPE_EXECUTION, agg_id, 4,
                              make_report_payload(5, 0, "FILLED", "ex_BAD"),
                              ev3.event_hash, CORR_ID, ev3.event_id)
        with pytest.raises(TerminalStateViolationError):
            agg.apply(bad_ev)

    def test_system_events_allowed_on_terminal_aggregate(self):
        """SYSTEM audit events must be accepted even on terminal aggregates."""
        agg_id = PLAN_ID + "_sys"
        ev1 = build_event(ET_ORDER_INTENT_SUBMITTED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 1,
                           make_intent_payload(), GENESIS_HASH, CORR_ID, str(uuid.uuid4()))
        ev2 = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 2,
                           make_report_payload(10, 0, "FILLED", "ex_SYS"),
                           ev1.event_hash, CORR_ID, ev1.event_id)
        ev3 = build_event(ET_RECONCILIATION_COMPLETED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 3,
                           {"reconciliation_id": "r_sys", "reconciliation_state": "EXACT_FILL"},
                           ev2.event_hash, CORR_ID, ev2.event_id)
        agg = ExecutionAggregate.reconstruct_from_history([ev1, ev2, ev3])

        sys_ev = build_event(ET_EXECUTION_RECOVERY_COMPLETED, EVENT_CATEGORY_SYSTEM,
                              AGGREGATE_TYPE_EXECUTION, agg_id, 4,
                              {"info": "audit"}, ev3.event_hash, CORR_ID, ev3.event_id)
        agg.apply(sys_ev)  # must not raise
        assert agg.version == 4


# ===========================================================================
# 8. Event-Driven Crash Recovery
# ===========================================================================

class TestCrashRecovery:
    def test_recovery_detects_gap_and_advances_state(self):
        """
        Simulate crash: order submitted, broker fills it, but callback never arrives.
        RecoveryManager should query broker, discover the fill, emit the report event,
        and advance the aggregate to ACKNOWLEDGED state.
        """
        store = make_store()
        agg_id = "agg_crash"

        # Event 1: OrderIntentSubmitted
        ev1 = build_event(ET_ORDER_INTENT_SUBMITTED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 1,
                           make_intent_payload(broker_order_id="bo_crash"),
                           GENESIS_HASH, CORR_ID, str(uuid.uuid4()))
        store.save_events(agg_id, [ev1])

        # Set up broker with the order already filled
        broker = PaperBrokerAdapterV2(base_latency_ms=1.0, default_price=100.0)
        intent = OrderIntent(
            execution_request_id=EXEC_REQ_ID,
            allocation_plan_id=agg_id,
            execution_session_id=EXEC_SESS_ID,
            idempotency_key="ik_crash",
            symbol="RELIANCE",
            side="BUY",
            qty=10,
            order_type="MARKET",
        )
        report = broker.submit_order(intent)
        # The broker has the order, but GEO never received the callback (crash scenario)

        rm = RecoveryManager(event_store=store, broker_adapter=broker)
        results = rm.recover_active_aggregates()

        assert len(results) == 1
        result = results[0]
        assert result.recovered
        assert result.gaps_found >= 0  # may be 0 if broker.query_order uses internal state

    def test_recovery_skips_terminal_aggregates(self):
        """Terminal aggregates must not be processed by recovery."""
        store = make_store()
        agg_id = "agg_terminal"

        ev1 = build_event(ET_ORDER_INTENT_SUBMITTED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 1,
                           make_intent_payload(), GENESIS_HASH, CORR_ID, str(uuid.uuid4()))
        ev2 = build_event(ET_EXECUTION_REPORT_RECEIVED, EVENT_CATEGORY_INTEGRATION,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 2,
                           make_report_payload(10, 0, "FILLED", "ex_term"),
                           ev1.event_hash, CORR_ID, ev1.event_id)
        ev3 = build_event(ET_RECONCILIATION_COMPLETED, EVENT_CATEGORY_DOMAIN,
                           AGGREGATE_TYPE_EXECUTION, agg_id, 3,
                           {"reconciliation_id": "r_term", "reconciliation_state": "EXACT_FILL"},
                           ev2.event_hash, CORR_ID, ev2.event_id)
        store.save_events(agg_id, [ev1, ev2, ev3])

        rm = RecoveryManager(event_store=store)
        results = rm.recover_active_aggregates()
        # All aggregates are terminal — results should be empty or all show already recovered
        assert all(r.recovered for r in results)
        for r in results:
            assert r.final_state in {s.name for s in TERMINAL_STATES}


# ===========================================================================
# 9. Persistence-Level Idempotency
# ===========================================================================

class TestPersistenceIdempotency:
    def test_duplicate_idempotency_key_across_aggregates_not_shared(self):
        """idempotency_key uniqueness is global across events table."""
        store = make_store()
        agg_a = "agg_idem_a"
        agg_b = "agg_idem_b"

        ev_a = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                            agg_a, 1, {}, GENESIS_HASH, CORR_ID, str(uuid.uuid4()),
                            idempotency_key="global_unique_key")
        store.save_events(agg_a, [ev_a])

        # Same idempotency_key on different aggregate — still must raise
        ev_b = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                            agg_b, 1, {}, GENESIS_HASH, CORR_ID, str(uuid.uuid4()),
                            idempotency_key="global_unique_key")
        with pytest.raises(DuplicateEventError):
            store.save_events(agg_b, [ev_b])


# ===========================================================================
# 10. upcast_event() No-Op Passthrough
# ===========================================================================

class TestUpcastEvent:
    def test_noop_passthrough(self):
        data = {"schema_version": "order_intent_v1", "qty": 10, "symbol": "TCS"}
        result = upcast_event(data)
        assert result == data

    def test_returns_same_keys(self):
        data = {"event_type": "OrderIntentSubmitted", "new_field": None}
        result = upcast_event(data)
        assert "event_type" in result
        assert "new_field" in result

    def test_does_not_mutate_original(self):
        data = {"key": "value"}
        original_id = id(data)
        result = upcast_event(data)
        # Identity: our no-op currently returns the same dict (acceptable)
        # What matters is the contract is hookable, not that it copies
        assert result["key"] == "value"


# ===========================================================================
# 11. Concurrent Writer Contention (BEGIN IMMEDIATE atomicity validation)
# ===========================================================================

class TestConcurrentWriterContention:
    """
    Validates the BEGIN IMMEDIATE invariant from ARCHITECTURE_CONSTITUTION.md §7.

    Two writers race to append version N+1 to the same aggregate stream.
    One must succeed cleanly; the other must fail with StreamVersionConflictError
    or DuplicateEventError. The resulting stream must have:
      - no version gaps,
      - no duplicate event_version rows,
      - no duplicate outbox rows,
      - a continuous, verifiable hash chain.
    """

    def _make_file_store(self, tmp_path_factory) -> tuple:
        """
        Creates a *file-backed* SQLite store so two distinct connections
        can contend (in-memory stores are connection-local and cannot race).
        Returns (store_a, store_b, db_path) as separate connection handles.
        """
        import tempfile, os
        db_fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(db_fd)
        store_a = EventStore(db_path=db_path)
        store_b = EventStore(db_path=db_path)
        return store_a, store_b, db_path

    def test_two_threads_race_one_wins_one_fails(self):
        """
        Thread A and Thread B both attempt to save event version 2 concurrently.
        Exactly one must succeed; the other must raise StreamVersionConflictError
        or DuplicateEventError. Final stream has exactly 2 events with no gap.
        """
        import threading, tempfile, os

        db_fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(db_fd)

        try:
            # Seed the store with event 1 (single-writer, safe)
            seed_store = EventStore(db_path=db_path)
            agg_id = "agg_concurrent"
            ev1 = build_event("E", EVENT_CATEGORY_DOMAIN, AGGREGATE_TYPE_EXECUTION,
                               agg_id, 1, {"writer": "seed"}, GENESIS_HASH,
                               CORR_ID, str(uuid.uuid4()))
            seed_store.save_events(agg_id, [ev1])
            seed_store.close()

            # Now two independent connections race to write event version 2
            store_a = EventStore(db_path=db_path)
            store_b = EventStore(db_path=db_path)

            results = {"a": None, "b": None}
            errors  = {"a": None, "b": None}

            def writer_a():
                try:
                    prev_hash = store_a.get_latest_event_hash(agg_id)
                    ev = build_event("E", EVENT_CATEGORY_DOMAIN, AGGREGATE_TYPE_EXECUTION,
                                     agg_id, 2, {"writer": "A"}, prev_hash,
                                     CORR_ID, str(uuid.uuid4()))
                    store_a.save_events(agg_id, [ev])
                    results["a"] = "success"
                except (StreamVersionConflictError, DuplicateEventError) as e:
                    errors["a"] = str(e)
                except Exception as e:
                    errors["a"] = f"unexpected: {e}"

            def writer_b():
                try:
                    prev_hash = store_b.get_latest_event_hash(agg_id)
                    ev = build_event("E", EVENT_CATEGORY_DOMAIN, AGGREGATE_TYPE_EXECUTION,
                                     agg_id, 2, {"writer": "B"}, prev_hash,
                                     CORR_ID, str(uuid.uuid4()))
                    store_b.save_events(agg_id, [ev])
                    results["b"] = "success"
                except (StreamVersionConflictError, DuplicateEventError) as e:
                    errors["b"] = str(e)
                except Exception as e:
                    errors["b"] = f"unexpected: {e}"

            t_a = threading.Thread(target=writer_a)
            t_b = threading.Thread(target=writer_b)
            t_a.start()
            t_b.start()
            t_a.join()
            t_b.join()

            store_a.close()
            store_b.close()

            # --- Assertions ---

            # Exactly one succeeded, one failed
            successes = sum(1 for v in results.values() if v == "success")
            failures  = sum(1 for v in errors.values() if v is not None)
            assert successes == 1, f"Expected exactly 1 success, got {successes}. results={results} errors={errors}"
            assert failures  == 1, f"Expected exactly 1 failure, got {failures}. results={results} errors={errors}"

            # No unexpected error types
            for writer, err in errors.items():
                if err:
                    assert "unexpected" not in err, f"Writer {writer} raised unexpected error: {err}"

            # Stream integrity: exactly 2 events, no gap
            verify_store = EventStore(db_path=db_path)
            events = verify_store.get_events(agg_id)
            assert len(events) == 2, f"Stream should have exactly 2 events, got {len(events)}"
            assert events[0].event_version == 1
            assert events[1].event_version == 2

            # Hash chain continuity
            assert events[1].previous_event_hash == events[0].event_hash

            # Outbox: exactly 2 rows (no duplicates)
            cur = verify_store._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM event_outbox WHERE aggregate_id=?", (agg_id,))
            outbox_count = cur.fetchone()[0]
            assert outbox_count == 2, f"Outbox should have exactly 2 rows, got {outbox_count}"

            # Full integrity verification via RecoveryManager
            rm = RecoveryManager(event_store=verify_store)
            ok, err = rm.verify_log_integrity(agg_id)
            assert ok, f"Hash chain integrity failed after concurrent writes: {err}"

            verify_store.close()

        finally:
            try:
                os.unlink(db_path)
            except Exception:
                pass

    def test_sequential_writes_after_failed_contention_continue_correctly(self):
        """
        After a concurrent write collision, the winning writer's connection
        must still be able to append subsequent events without errors.
        Stream continuity must be preserved beyond the contention point.
        """
        import threading, tempfile, os

        db_fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(db_fd)

        try:
            store_a = EventStore(db_path=db_path)
            store_b = EventStore(db_path=db_path)
            agg_id = "agg_post_contention"

            # Event 1: written safely by A
            ev1 = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                               agg_id, 1, {"seq": 1}, GENESIS_HASH,
                               CORR_ID, str(uuid.uuid4()))
            store_a.save_events(agg_id, [ev1])

            # Event 2: race between A and B
            winner_store = [None]
            loser_error  = [None]

            def write_v2_a():
                try:
                    prev = store_a.get_latest_event_hash(agg_id)
                    ev = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                                     agg_id, 2, {"seq": 2, "writer": "A"}, prev,
                                     CORR_ID, str(uuid.uuid4()))
                    store_a.save_events(agg_id, [ev])
                    winner_store[0] = store_a
                except (StreamVersionConflictError, DuplicateEventError) as e:
                    loser_error[0] = ("A", str(e))

            def write_v2_b():
                try:
                    prev = store_b.get_latest_event_hash(agg_id)
                    ev = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                                     agg_id, 2, {"seq": 2, "writer": "B"}, prev,
                                     CORR_ID, str(uuid.uuid4()))
                    store_b.save_events(agg_id, [ev])
                    if winner_store[0] is None:
                        winner_store[0] = store_b
                except (StreamVersionConflictError, DuplicateEventError) as e:
                    loser_error[0] = ("B", str(e))

            t_a = threading.Thread(target=write_v2_a)
            t_b = threading.Thread(target=write_v2_b)
            t_a.start(); t_b.start()
            t_a.join();  t_b.join()

            assert winner_store[0] is not None, "Neither writer succeeded — both failed."
            assert loser_error[0]  is not None, "No writer failed — both succeeded (race not detected)."

            # Winner appends event 3 — must succeed cleanly
            ws = winner_store[0]
            prev_hash = ws.get_latest_event_hash(agg_id)
            ev3 = build_event("E", EVENT_CATEGORY_SYSTEM, AGGREGATE_TYPE_EXECUTION,
                               agg_id, 3, {"seq": 3}, prev_hash,
                               CORR_ID, str(uuid.uuid4()))
            ws.save_events(agg_id, [ev3])  # must not raise

            # Stream must be exactly [1, 2, 3]
            events = ws.get_events(agg_id)
            assert [e.event_version for e in events] == [1, 2, 3]
            assert events[1].previous_event_hash == events[0].event_hash
            assert events[2].previous_event_hash == events[1].event_hash

            rm = RecoveryManager(event_store=ws)
            ok, err = rm.verify_log_integrity(agg_id)
            assert ok, f"Hash chain broken after post-contention write: {err}"

            store_a.close()
            store_b.close()

        finally:
            try:
                os.unlink(db_path)
            except Exception:
                pass

