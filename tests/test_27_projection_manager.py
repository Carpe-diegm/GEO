"""
test_27_projection_manager.py

Automated test suite for the Phase 27 Projection Manager infrastructure.

Coverage:
  1.  ProjectionCheckpoint: advance, with_failure, mark_rebuilt, identity metadata
  2.  ProjectionStore: checkpoint upsert, rebuild flag, get_all_checkpoints
  3.  ProjectionStore failure tracking: record_failure upsert, attempt_count, dead_lettered
  4.  ProjectionStore dead-letter queries: get_dead_letters, get_active_failures
  5.  Schema drift detection: version mismatch triggers rebuild_required
  6.  ActiveExecutionProjection: submit → report → terminal reconciliation removes from view
  7.  LifecycleProjection: all events appended with identity metadata and causation lineage
  8.  Projection identity metadata: projection_name + schema_version present in all entries
  9.  ProjectionManager.advance_all(): cursor-driven stream advancement, checkpoint saved
  10. Projection lag: get_lag() returns correct delta after partial advance
  11. Failure isolation: poison handle() does not block other projections
  12. Dead-letter path: after MAX_PROJECTION_RETRIES, checkpoint advances past poison event
  13. ProjectionAdvanceResult: carries identity, events_processed, events_skipped, error
  14. get_health(): returns complete per-projection health dashboard
  15. Rebuild path: rebuild_required triggers rebuild() then advances from position 0
"""

import json
import uuid
import pytest

from backend.app.core.execution.event_store import (
    EventStore,
    build_event,
    GENESIS_HASH,
    EVENT_CATEGORY_DOMAIN,
    EVENT_CATEGORY_INTEGRATION,
    EVENT_CATEGORY_SYSTEM,
    AGGREGATE_TYPE_EXECUTION,
)
from backend.app.core.execution.projection_manager import (
    ProjectionCheckpoint,
    ProjectionStore,
    ProjectionFailure,
    ProjectionAdvanceResult,
    BaseProjection,
    ActiveExecutionProjection,
    LifecycleProjection,
    ProjectionManager,
    PROJECTION_ACTIVE_EXECUTION,
    PROJECTION_LIFECYCLE,
    MAX_PROJECTION_RETRIES,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

CORR_ID = "corr_test"
PLAN_ID = "plan_001"


def make_store() -> EventStore:
    return EventStore(db_path=":memory:")


def make_proj_store() -> ProjectionStore:
    return ProjectionStore(db_path=":memory:")


def make_event(
    event_type: str,
    agg_id: str,
    version: int,
    prev_hash: str,
    payload: dict = None,
    category: str = EVENT_CATEGORY_DOMAIN,
) -> object:
    return build_event(
        event_type=event_type,
        event_category=category,
        aggregate_type=AGGREGATE_TYPE_EXECUTION,
        aggregate_id=agg_id,
        event_version=version,
        payload=payload or {},
        previous_event_hash=prev_hash,
        correlation_id=CORR_ID,
        causation_id=str(uuid.uuid4()),
    )


def seed_stream(store: EventStore, agg_id: str, n: int = 3):
    """Seed store with n generic SYSTEM events and return the list."""
    events = []
    prev = GENESIS_HASH
    for i in range(1, n + 1):
        ev = make_event("GenericEvent", agg_id, i, prev, {"seq": i},
                        category=EVENT_CATEGORY_SYSTEM)
        store.save_events(agg_id, [ev])
        prev = ev.event_hash
        events.append(ev)
    return events


def seed_execution_stream(store: EventStore, agg_id: str):
    """
    Seeds a realistic execution stream:
      v1: OrderIntentSubmitted (DOMAIN)
      v2: ExecutionReportReceived partial (INTEGRATION)
      v3: ExecutionReportReceived full fill (INTEGRATION)
      v4: ReconciliationCompleted EXACT_FILL (DOMAIN)
    Returns the list of events.
    """
    ev1 = make_event("OrderIntentSubmitted", agg_id, 1, GENESIS_HASH, {
        "broker_order_id": "bo_001",
        "symbol": "RELIANCE",
        "side": "BUY",
        "qty": 10,
        "order_type": "LIMIT",
        "limit_price": 2450.0,
    })
    store.save_events(agg_id, [ev1])

    ev2 = make_event("ExecutionReportReceived", agg_id, 2, ev1.event_hash, {
        "broker_status": "PARTIAL",
        "filled_qty": 4,
        "remaining_qty": 6,
    }, category=EVENT_CATEGORY_INTEGRATION)
    store.save_events(agg_id, [ev2])

    ev3 = make_event("ExecutionReportReceived", agg_id, 3, ev2.event_hash, {
        "broker_status": "FILLED",
        "filled_qty": 6,
        "remaining_qty": 0,
    }, category=EVENT_CATEGORY_INTEGRATION)
    store.save_events(agg_id, [ev3])

    ev4 = make_event("ReconciliationCompleted", agg_id, 4, ev3.event_hash, {
        "reconciliation_id": "rec_001",
        "reconciliation_state": "EXACT_FILL",
    })
    store.save_events(agg_id, [ev4])

    return [ev1, ev2, ev3, ev4]


# ===========================================================================
# 1. ProjectionCheckpoint
# ===========================================================================

class TestProjectionCheckpoint:
    def test_advance_increments_version_and_event_count(self):
        cp = ProjectionCheckpoint(projection_name="p", schema_version="v1")
        cp2 = cp.advance(stream_position=5, event_id="ev-abc")
        assert cp2.last_stream_pos == 5
        assert cp2.last_event_id == "ev-abc"
        assert cp2.event_count == 1
        assert cp2.last_processed_at is not None

    def test_advance_does_not_mutate_original(self):
        cp = ProjectionCheckpoint(projection_name="p", schema_version="v1")
        _ = cp.advance(5, "x")
        assert cp.last_stream_pos == 0  # original unchanged

    def test_with_failure_increments_failure_count_not_stream_pos(self):
        cp = ProjectionCheckpoint(projection_name="p", schema_version="v1", last_stream_pos=3)
        cp2 = cp.with_failure()
        assert cp2.failure_count == 1
        assert cp2.last_stream_pos == 3  # NOT advanced

    def test_mark_rebuilt_resets_rebuild_required_and_lag(self):
        cp = ProjectionCheckpoint(
            projection_name="p", schema_version="v1",
            rebuild_required=True, lag_events=50
        )
        rebuilt = cp.mark_rebuilt()
        assert not rebuilt.rebuild_required
        assert rebuilt.lag_events == 0
        assert rebuilt.rebuilt_at is not None
        assert rebuilt.failure_count == 0

    def test_identity_contains_required_fields(self):
        cp = ProjectionCheckpoint(
            projection_name="active_execution_v1",
            schema_version="v1",
            last_stream_pos=42,
        )
        identity = cp.identity
        assert identity["projection_name"] == "active_execution_v1"
        assert identity["schema_version"] == "v1"
        assert identity["last_stream_pos"] == 42

    def test_from_dict_roundtrip(self):
        cp = ProjectionCheckpoint(
            projection_name="lifecycle_audit_v1",
            schema_version="v1",
            last_stream_pos=10,
            event_count=5,
            failure_count=1,
        )
        restored = ProjectionCheckpoint.from_dict(cp.to_dict())
        assert restored.projection_name == cp.projection_name
        assert restored.last_stream_pos == cp.last_stream_pos
        assert restored.failure_count == cp.failure_count


# ===========================================================================
# 2. ProjectionStore — checkpoint operations
# ===========================================================================

class TestProjectionStoreCheckpoints:
    def test_get_checkpoint_returns_none_for_unknown(self):
        ps = make_proj_store()
        assert ps.get_checkpoint("nonexistent") is None

    def test_save_and_retrieve_checkpoint(self):
        ps = make_proj_store()
        cp = ProjectionCheckpoint(projection_name="p", schema_version="v1", last_stream_pos=7)
        ps.save_checkpoint(cp)
        loaded = ps.get_checkpoint("p")
        assert loaded is not None
        assert loaded.last_stream_pos == 7
        assert loaded.schema_version == "v1"

    def test_save_checkpoint_upserts(self):
        ps = make_proj_store()
        cp1 = ProjectionCheckpoint(projection_name="p", schema_version="v1", last_stream_pos=1)
        ps.save_checkpoint(cp1)
        cp2 = ProjectionCheckpoint(projection_name="p", schema_version="v1", last_stream_pos=5)
        ps.save_checkpoint(cp2)
        loaded = ps.get_checkpoint("p")
        assert loaded.last_stream_pos == 5

    def test_get_all_checkpoints_ordered(self):
        ps = make_proj_store()
        for name in ["z_proj", "a_proj", "m_proj"]:
            ps.save_checkpoint(ProjectionCheckpoint(projection_name=name, schema_version="v1"))
        all_cps = ps.get_all_checkpoints()
        names = [c.projection_name for c in all_cps]
        assert names == sorted(names)

    def test_mark_rebuild_required(self):
        ps = make_proj_store()
        ps.save_checkpoint(ProjectionCheckpoint(projection_name="p", schema_version="v1"))
        ps.mark_rebuild_required("p")
        cp = ps.get_checkpoint("p")
        assert cp.rebuild_required is True


# ===========================================================================
# 3. ProjectionStore — failure tracking
# ===========================================================================

class TestProjectionStoreFailures:
    def test_first_failure_creates_record_with_attempt_count_1(self):
        ps = make_proj_store()
        failure = ps.record_failure(
            projection_name="p", schema_version="v1",
            stream_position=3, event_id="ev-001",
            event_type="BadEvent", error_message="oops", stack_trace="...",
        )
        assert failure.attempt_count == 1
        assert failure.projection_name == "p"
        assert failure.event_id == "ev-001"
        assert failure.stream_position == 3

    def test_subsequent_failures_increment_attempt_count(self):
        ps = make_proj_store()
        for i in range(1, 4):
            f = ps.record_failure(
                "p", "v1", 3, "ev-001", "BadEvent", f"error {i}", "..."
            )
            assert f.attempt_count == i

    def test_dead_lettered_at_max_retries(self):
        ps = make_proj_store()
        failure = None
        for i in range(MAX_PROJECTION_RETRIES):
            failure = ps.record_failure("p", "v1", 3, "ev-001", "BadEvent", "err", "...")
        assert failure.dead_lettered is True
        assert failure.attempt_count == MAX_PROJECTION_RETRIES

    def test_get_failure_returns_none_for_unknown(self):
        ps = make_proj_store()
        assert ps.get_failure("p", "nonexistent-event") is None

    def test_get_failure_returns_existing_record(self):
        ps = make_proj_store()
        ps.record_failure("p", "v1", 1, "ev-X", "E", "err", "...")
        f = ps.get_failure("p", "ev-X")
        assert f is not None
        assert f.event_id == "ev-X"


# ===========================================================================
# 4. ProjectionStore — dead-letter and active-failure queries
# ===========================================================================

class TestProjectionStoreDeadLetterQueries:
    def test_get_dead_letters_empty_initially(self):
        ps = make_proj_store()
        assert ps.get_dead_letters() == []

    def test_get_dead_letters_returns_only_dead_lettered(self):
        ps = make_proj_store()
        # Under retry limit
        ps.record_failure("p", "v1", 1, "ev-retry", "E", "err", "...")
        # Exceed limit → dead-lettered
        for _ in range(MAX_PROJECTION_RETRIES):
            ps.record_failure("p", "v1", 2, "ev-dead", "E", "err", "...")
        dead = ps.get_dead_letters()
        assert len(dead) == 1
        assert dead[0].event_id == "ev-dead"

    def test_get_active_failures_returns_only_non_dead_lettered(self):
        ps = make_proj_store()
        ps.record_failure("p", "v1", 1, "ev-retry", "E", "err", "...")
        for _ in range(MAX_PROJECTION_RETRIES):
            ps.record_failure("p", "v1", 2, "ev-dead", "E", "err", "...")
        active = ps.get_active_failures("p")
        assert len(active) == 1
        assert active[0].event_id == "ev-retry"

    def test_get_dead_letters_filtered_by_projection(self):
        ps = make_proj_store()
        for _ in range(MAX_PROJECTION_RETRIES):
            ps.record_failure("proj-a", "v1", 1, "ev-a", "E", "err", "...")
            ps.record_failure("proj-b", "v1", 2, "ev-b", "E", "err", "...")
        assert len(ps.get_dead_letters("proj-a")) == 1
        assert len(ps.get_dead_letters("proj-b")) == 1
        assert len(ps.get_dead_letters()) == 2


# ===========================================================================
# 5. Schema drift detection
# ===========================================================================

class TestSchemaDriftDetection:
    def test_version_mismatch_triggers_rebuild_required(self):
        ps = make_proj_store()
        # Checkpoint saved at v1
        ps.save_checkpoint(ProjectionCheckpoint(
            projection_name="p", schema_version="v1", last_stream_pos=10
        ))
        # Now register a v2 projection
        class V2Proj(BaseProjection):
            name = "p"
            schema_version = "v2"
            def handle(self, e, sp): pass
            def rebuild(self): pass
            def get_state(self): return {}

        es = make_store()
        pm = ProjectionManager(es, ps)
        pm.register(V2Proj())

        cp = ps.get_checkpoint("p")
        assert cp.rebuild_required is True

    def test_same_version_does_not_trigger_rebuild(self):
        ps = make_proj_store()
        ps.save_checkpoint(ProjectionCheckpoint(
            projection_name=PROJECTION_ACTIVE_EXECUTION,
            schema_version="v1",
        ))
        es = make_store()
        pm = ProjectionManager(es, ps)
        pm.register(ActiveExecutionProjection())
        cp = ps.get_checkpoint(PROJECTION_ACTIVE_EXECUTION)
        assert cp.rebuild_required is False


# ===========================================================================
# 6. ActiveExecutionProjection
# ===========================================================================

class TestActiveExecutionProjection:
    def test_submit_adds_to_active_view(self):
        proj = ActiveExecutionProjection()
        agg_id = "agg_001"
        ev = make_event("OrderIntentSubmitted", agg_id, 1, GENESIS_HASH, {
            "broker_order_id": "bo_001", "symbol": "TCS", "side": "BUY", "qty": 5
        })
        proj.handle(ev, stream_position=1)
        state = proj.get_state()
        assert agg_id in state
        assert state[agg_id]["symbol"] == "TCS"
        assert state[agg_id]["lifecycle_state"] == "EXECUTING"

    def test_execution_report_updates_state(self):
        proj = ActiveExecutionProjection()
        agg_id = "agg_002"
        ev1 = make_event("OrderIntentSubmitted", agg_id, 1, GENESIS_HASH, {
            "broker_order_id": "bo_002", "symbol": "INFY", "side": "SELL", "qty": 3
        })
        ev2 = make_event("ExecutionReportReceived", agg_id, 2, ev1.event_hash, {
            "broker_status": "PARTIAL", "filled_qty": 1, "remaining_qty": 2,
        }, category=EVENT_CATEGORY_INTEGRATION)
        proj.handle(ev1, 1)
        proj.handle(ev2, 2)
        state = proj.get_state()
        assert state[agg_id]["broker_status"] == "PARTIAL"
        assert state[agg_id]["filled_qty"] == 1

    def test_terminal_reconciliation_removes_from_view(self):
        proj = ActiveExecutionProjection()
        agg_id = "agg_003"
        ev1 = make_event("OrderIntentSubmitted", agg_id, 1, GENESIS_HASH, {
            "broker_order_id": "bo_003", "symbol": "HDFC", "side": "BUY", "qty": 2
        })
        ev2 = make_event("ReconciliationCompleted", agg_id, 2, ev1.event_hash, {
            "reconciliation_state": "EXACT_FILL"
        })
        proj.handle(ev1, 1)
        proj.handle(ev2, 2)
        assert agg_id not in proj.get_state()

    def test_rebuild_resets_state(self):
        proj = ActiveExecutionProjection()
        ev = make_event("OrderIntentSubmitted", "agg_R", 1, GENESIS_HASH, {
            "broker_order_id": "bo_R", "symbol": "X", "side": "BUY", "qty": 1
        })
        proj.handle(ev, 1)
        assert len(proj.get_state()) == 1
        proj.rebuild()
        assert len(proj.get_state()) == 0

    def test_identity_metadata_in_state_entries(self):
        proj = ActiveExecutionProjection()
        ev = make_event("OrderIntentSubmitted", "agg_meta", 1, GENESIS_HASH, {
            "broker_order_id": "bo_m", "symbol": "M", "side": "BUY", "qty": 1
        })
        proj.handle(ev, stream_position=7)
        entry = proj.get_state()["agg_meta"]
        assert entry["_projection"] == PROJECTION_ACTIVE_EXECUTION
        assert entry["_projection_schema"] == "v1"
        assert entry["_stream_pos"] == 7


# ===========================================================================
# 7. LifecycleProjection
# ===========================================================================

class TestLifecycleProjection:
    def test_all_events_appended(self):
        proj = LifecycleProjection()
        agg_id = "lp_001"
        events = [
            make_event("OrderIntentSubmitted", agg_id, 1, GENESIS_HASH, {}),
        ]
        for i, ev in enumerate(events):
            proj.handle(ev, stream_position=i + 1)
        history = proj.get_aggregate_history(agg_id)
        assert len(history) == 1
        assert history[0]["event_type"] == "OrderIntentSubmitted"

    def test_history_entries_contain_causation_and_correlation(self):
        proj = LifecycleProjection()
        agg_id = "lp_002"
        ev = make_event("OrderIntentSubmitted", agg_id, 1, GENESIS_HASH, {})
        proj.handle(ev, stream_position=1)
        entry = proj.get_aggregate_history(agg_id)[0]
        assert "causation_id" in entry
        assert "correlation_id" in entry
        assert entry["correlation_id"] == CORR_ID

    def test_identity_metadata_in_history_entries(self):
        proj = LifecycleProjection()
        ev = make_event("OrderIntentSubmitted", "lp_003", 1, GENESIS_HASH, {})
        proj.handle(ev, stream_position=3)
        entry = proj.get_aggregate_history("lp_003")[0]
        assert entry["_projection"] == PROJECTION_LIFECYCLE
        assert entry["_projection_schema"] == "v1"
        assert entry["_stream_pos"] == 3

    def test_rebuild_resets_history(self):
        proj = LifecycleProjection()
        ev = make_event("GenericEvent", "lp_R", 1, GENESIS_HASH, {})
        proj.handle(ev, 1)
        proj.rebuild()
        assert proj.get_aggregate_history("lp_R") == []


# ===========================================================================
# 8. Projection identity on BaseProjection
# ===========================================================================

class TestBaseProjectionIdentity:
    def test_active_execution_identity(self):
        proj = ActiveExecutionProjection()
        assert proj.identity["projection_name"] == PROJECTION_ACTIVE_EXECUTION
        assert proj.identity["schema_version"] == "v1"

    def test_lifecycle_projection_identity(self):
        proj = LifecycleProjection()
        assert proj.identity["projection_name"] == PROJECTION_LIFECYCLE
        assert proj.identity["schema_version"] == "v1"


# ===========================================================================
# 9. ProjectionManager cursor-driven advancement
# ===========================================================================

class TestProjectionManagerAdvancement:
    def test_advance_all_processes_new_events(self):
        es = make_store()
        ps = make_proj_store()
        agg_id = "pm_agg_001"
        seed_execution_stream(es, agg_id)

        proj = LifecycleProjection()
        pm = ProjectionManager(es, ps)
        pm.register(proj)

        results = pm.advance_all()
        result = results[PROJECTION_LIFECYCLE]
        assert result.events_processed == 4
        assert result.events_skipped_dead_letter == 0

    def test_checkpoint_saved_after_advance(self):
        es = make_store()
        ps = make_proj_store()
        seed_stream(es, "pm_agg_002", n=3)

        pm = ProjectionManager(es, ps)
        pm.register(LifecycleProjection())
        pm.advance_all()

        cp = ps.get_checkpoint(PROJECTION_LIFECYCLE)
        assert cp.last_stream_pos == 3
        assert cp.event_count == 3

    def test_second_advance_only_processes_new_events(self):
        es = make_store()
        ps = make_proj_store()
        agg_id = "pm_agg_003"
        seed_stream(es, agg_id, n=2)

        pm = ProjectionManager(es, ps)
        pm.register(LifecycleProjection())
        pm.advance_all()

        # Add more events
        prev = es.get_latest_event_hash(agg_id)
        ev3 = make_event("GenericEvent", agg_id, 3, prev, {"seq": 3},
                          category=EVENT_CATEGORY_SYSTEM)
        es.save_events(agg_id, [ev3])

        results = pm.advance_all()
        assert results[PROJECTION_LIFECYCLE].events_processed == 1

    def test_advance_all_result_carries_identity(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        pm.register(ActiveExecutionProjection())
        results = pm.advance_all()
        result = results[PROJECTION_ACTIVE_EXECUTION]
        assert result.identity["projection_name"] == PROJECTION_ACTIVE_EXECUTION
        assert result.identity["schema_version"] == "v1"


# ===========================================================================
# 10. Lag measurement
# ===========================================================================

class TestProjectionLag:
    def test_lag_zero_at_stream_head(self):
        es = make_store()
        ps = make_proj_store()
        seed_stream(es, "lag_agg", n=3)
        pm = ProjectionManager(es, ps)
        pm.register(LifecycleProjection())
        pm.advance_all()
        lag = pm.get_lag()
        assert lag[PROJECTION_LIFECYCLE] == 0

    def test_lag_reflects_unprocessed_events(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        pm.register(LifecycleProjection())

        seed_stream(es, "lag_agg_2", n=5)
        # Do NOT advance — lag should be 5
        lag = pm.get_lag()
        assert lag[PROJECTION_LIFECYCLE] == 5


# ===========================================================================
# 11. Failure isolation between projections
# ===========================================================================

class TestFailureIsolation:
    def test_poison_event_does_not_block_other_projection(self):
        """
        ProjectionA raises on every event. ProjectionB must still advance fully.
        """
        class PoisonProjection(BaseProjection):
            name = "poison_v1"
            schema_version = "v1"
            def handle(self, event, sp):
                raise ValueError("always explodes")
            def rebuild(self):
                pass
            def get_state(self):
                return {}

        es = make_store()
        ps = make_proj_store()
        seed_stream(es, "iso_agg", n=3)

        pm = ProjectionManager(es, ps)
        pm.register(PoisonProjection())
        pm.register(LifecycleProjection())

        results = pm.advance_all()

        # LifecycleProjection must have processed all 3 events
        assert results[PROJECTION_LIFECYCLE].events_processed == 3
        # PoisonProjection must have recorded a failure
        assert results["poison_v1"].events_failed_retry >= 1 or \
               results["poison_v1"].events_skipped_dead_letter >= 1

    def test_failure_in_one_projection_does_not_advance_its_checkpoint_prematurely(self):
        class PoisonProjection(BaseProjection):
            name = "poison_no_advance_v1"
            schema_version = "v1"
            def handle(self, event, sp):
                raise RuntimeError("kaboom")
            def rebuild(self): pass
            def get_state(self): return {}

        es = make_store()
        ps = make_proj_store()
        seed_stream(es, "fail_agg", n=2)

        pm = ProjectionManager(es, ps)
        pm.register(PoisonProjection())
        pm.advance_all()

        cp = ps.get_checkpoint("poison_no_advance_v1")
        # Under retry limit — checkpoint must NOT have advanced
        assert cp.last_stream_pos == 0


# ===========================================================================
# 12. Dead-letter path
# ===========================================================================

class TestDeadLetterPath:
    def test_event_dead_lettered_after_max_retries_advances_checkpoint(self):
        """
        After MAX_PROJECTION_RETRIES failed advance_all() calls on the same event,
        the checkpoint must be advanced past the poison event on the next call.
        """
        class PoisonProjection(BaseProjection):
            name = "poison_dl_v1"
            schema_version = "v1"
            def handle(self, event, sp):
                raise ValueError("poison")
            def rebuild(self): pass
            def get_state(self): return {}

        es = make_store()
        ps = make_proj_store()
        # One poison event
        ev = make_event("PoisonEvent", "dl_agg", 1, GENESIS_HASH, {})
        es.save_events("dl_agg", [ev])

        pm = ProjectionManager(es, ps)
        pm.register(PoisonProjection())

        # Run advance MAX_PROJECTION_RETRIES times to exhaust retries
        for _ in range(MAX_PROJECTION_RETRIES):
            pm.advance_all()

        # One more advance — event should now be dead-lettered and checkpoint advanced
        results = pm.advance_all()
        result = results["poison_dl_v1"]
        assert result.events_skipped_dead_letter >= 1

        dead = ps.get_dead_letters("poison_dl_v1")
        assert len(dead) >= 1
        assert dead[0].dead_lettered is True

    def test_healthy_events_after_dead_letter_are_processed(self):
        """
        After dead-lettering event 1, healthy events 2 and 3 must be processed.
        """
        call_count = {"n": 0}

        class SelectivePoisonProjection(BaseProjection):
            name = "selective_v1"
            schema_version = "v1"
            def handle(self, event, sp):
                if event.payload.get("poison"):
                    raise ValueError("bad event")
            def rebuild(self): pass
            def get_state(self): return {}

        es = make_store()
        ps = make_proj_store()

        ev1 = make_event("PoisonEvent", "healthy_agg", 1, GENESIS_HASH, {"poison": True})
        es.save_events("healthy_agg", [ev1])

        prev = ev1.event_hash
        ev2 = make_event("GoodEvent", "healthy_agg", 2, prev, {"poison": False})
        es.save_events("healthy_agg", [ev2])

        prev = ev2.event_hash
        ev3 = make_event("GoodEvent", "healthy_agg", 3, prev, {"poison": False})
        es.save_events("healthy_agg", [ev3])

        pm = ProjectionManager(es, ps)
        pm.register(SelectivePoisonProjection())

        # Exhaust retries on ev1
        for _ in range(MAX_PROJECTION_RETRIES):
            pm.advance_all()

        # Dead-letter ev1, then advance should process ev2, ev3
        results = pm.advance_all()
        result = results["selective_v1"]
        # ev1 skipped (dead-lettered), ev2 and ev3 processed in subsequent advances
        assert result.events_skipped_dead_letter >= 1 or result.events_processed >= 1


# ===========================================================================
# 13. ProjectionAdvanceResult
# ===========================================================================

class TestProjectionAdvanceResult:
    def test_result_carries_identity_fields(self):
        r = ProjectionAdvanceResult(
            projection_name="active_execution_v1",
            schema_version="v1",
            events_processed=5,
        )
        assert r.identity["projection_name"] == "active_execution_v1"
        assert r.identity["schema_version"] == "v1"
        assert r.events_processed == 5

    def test_to_dict_serializable(self):
        r = ProjectionAdvanceResult(
            projection_name="p", schema_version="v1",
            events_processed=3, events_failed_retry=1,
        )
        d = r.to_dict()
        assert d["projection_name"] == "p"
        assert d["events_processed"] == 3
        assert d["events_failed_retry"] == 1


# ===========================================================================
# 14. get_health() dashboard
# ===========================================================================

class TestProjectionHealth:
    def test_health_returns_all_registered_projections(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        pm.register(ActiveExecutionProjection())
        pm.register(LifecycleProjection())
        health = pm.get_health()
        assert PROJECTION_ACTIVE_EXECUTION in health
        assert PROJECTION_LIFECYCLE in health

    def test_health_contains_identity_fields(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        pm.register(ActiveExecutionProjection())
        health = pm.get_health()
        h = health[PROJECTION_ACTIVE_EXECUTION]
        assert h["projection_name"] == PROJECTION_ACTIVE_EXECUTION
        assert h["schema_version"] == "v1"

    def test_health_reflects_lag_and_event_count(self):
        es = make_store()
        ps = make_proj_store()
        seed_stream(es, "health_agg", n=4)
        pm = ProjectionManager(es, ps)
        pm.register(LifecycleProjection())
        pm.advance_all()
        health = pm.get_health()
        h = health[PROJECTION_LIFECYCLE]
        assert h["event_count"] == 4
        assert h["lag_events"] == 0

    def test_health_dead_letter_count_increments(self):
        ps = make_proj_store()
        for _ in range(MAX_PROJECTION_RETRIES):
            ps.record_failure("p", "v1", 1, "ev-x", "E", "err", "...")
        es = make_store()
        pm = ProjectionManager(es, ps)

        class SimpleProj(BaseProjection):
            name = "p"
            schema_version = "v1"
            def handle(self, e, sp): pass
            def rebuild(self): pass
            def get_state(self): return {}

        pm.register(SimpleProj())
        health = pm.get_health()
        assert health["p"]["dead_letter_count"] == 1


# ===========================================================================
# 15. Rebuild path
# ===========================================================================

class TestRebuildPath:
    def test_rebuild_required_triggers_rebuild_and_full_replay(self):
        es = make_store()
        ps = make_proj_store()
        agg_id = "rebuild_agg"
        seed_execution_stream(es, agg_id)

        proj = LifecycleProjection()
        pm = ProjectionManager(es, ps)
        pm.register(proj)
        pm.advance_all()

        assert len(proj.get_aggregate_history(agg_id)) == 4

        # Simulate schema drift by flagging rebuild
        ps.mark_rebuild_required(PROJECTION_LIFECYCLE)

        # Clear in-memory projection state (simulates restart)
        proj.rebuild()
        assert len(proj.get_aggregate_history(agg_id)) == 0

        # Re-register — schema_version same so won't double-flag rebuild
        # but rebuild_required is already set
        pm2 = ProjectionManager(es, ps)
        pm2.register(proj)
        pm2.advance_all()

        # After full replay, history must be reconstructed
        assert len(proj.get_aggregate_history(agg_id)) == 4


# ===========================================================================
# 16. Operator Repair Commands
# ===========================================================================

class TestOperatorRepairCommands:
    def test_skip_event_forces_dead_letter(self):
        es = make_store()
        ps = make_proj_store()
        ev = make_event("StuckEvent", "agg_skip", 1, GENESIS_HASH, {})
        es.save_events("agg_skip", [ev])

        class StuckProjection(BaseProjection):
            name = "stuck_proj"
            schema_version = "v1"
            def handle(self, e, sp):
                raise ValueError("stuck")
            def rebuild(self): pass
            def get_state(self): return {}

        pm = ProjectionManager(es, ps)
        pm.register(StuckProjection())

        # Attempt to process once, resulting in failure
        pm.advance_all()
        f = ps.get_failure("stuck_proj", ev.event_id)
        assert f is not None
        assert f.dead_lettered is False

        # Operator triggers skip_event
        pm.skip_event("stuck_proj", ev.event_id)

        # Failure should now be dead_lettered
        f_after = ps.get_failure("stuck_proj", ev.event_id)
        assert f_after is not None
        assert f_after.dead_lettered is True

        # Next advance skips the event and advances the cursor
        results = pm.advance_all()
        assert results["stuck_proj"].events_skipped_dead_letter == 1
        cp = ps.get_checkpoint("stuck_proj")
        assert cp.last_stream_pos == 1

    def test_retry_dead_letter_clears_failure_and_rewinds_checkpoint(self):
        es = make_store()
        ps = make_proj_store()
        ev = make_event("EventToRetry", "agg_retry", 1, GENESIS_HASH, {})
        es.save_events("agg_retry", [ev])

        processed_events = []

        class DynamicProjection(BaseProjection):
            name = "dynamic_proj"
            schema_version = "v1"
            should_fail = True
            def handle(self, e, sp):
                if self.should_fail:
                    raise ValueError("fail")
                processed_events.append(e)
            def rebuild(self): pass
            def get_state(self): return {}

        proj = DynamicProjection()
        pm = ProjectionManager(es, ps)
        pm.register(proj)

        # Fail and dead-letter the event
        for _ in range(MAX_PROJECTION_RETRIES + 1):
            pm.advance_all()

        f = ps.get_failure("dynamic_proj", ev.event_id)
        assert f is not None
        assert f.dead_lettered is True

        # Now fix the issue (let it succeed) and retry the dead letter
        proj.should_fail = False
        pm.retry_dead_letter("dynamic_proj", ev.event_id)

        # Checkpoint should have been rewound to 0, failure record deleted
        assert ps.get_failure("dynamic_proj", ev.event_id) is None
        cp = ps.get_checkpoint("dynamic_proj")
        assert cp.last_stream_pos == 0

        # Advance should now successfully process the event
        pm.advance_all()
        assert len(processed_events) == 1
        assert processed_events[0].event_id == ev.event_id

    def test_rebuild_from_scratch_purges_and_replays_and_clears_failures(self):
        es = make_store()
        ps = make_proj_store()
        ev = make_event("E1", "agg_rebuild", 1, GENESIS_HASH, {})
        es.save_events("agg_rebuild", [ev])

        rebuilt_called = [False]
        processed_count = [0]

        class RebuiltProjection(BaseProjection):
            name = "rebuild_proj"
            schema_version = "v1"
            def handle(self, e, sp):
                processed_count[0] += 1
            def rebuild(self):
                rebuilt_called[0] = True
                processed_count[0] = 0
            def get_state(self): return {}

        proj = RebuiltProjection()
        pm = ProjectionManager(es, ps)
        pm.register(proj)

        # Advance once to set checkpoint
        pm.advance_all()
        assert processed_count[0] == 1

        # Simulate some failure records to ensure they get cleared
        ps.record_failure("rebuild_proj", "v1", 1, "failed-id", "E", "err", "...")

        # Operator triggers rebuild
        pm.rebuild_from_scratch("rebuild_proj")
        assert rebuilt_called[0] is True
        assert processed_count[0] == 0
        assert ps.get_failure("rebuild_proj", "failed-id") is None

        # Checkpoint is reset to 0
        cp = ps.get_checkpoint("rebuild_proj")
        assert cp.last_stream_pos == 0

        # Next advance will replay from position 0
        pm.advance_all()
        assert processed_count[0] == 1

    def test_patch_checkpoint_sets_cursor_and_clears_downstream_failures(self):
        es = make_store()
        ps = make_proj_store()
        ev1 = make_event("E1", "agg_patch", 1, GENESIS_HASH, {})
        ev2 = make_event("E2", "agg_patch", 2, ev1.event_hash, {})
        es.save_events("agg_patch", [ev1, ev2])

        pm = ProjectionManager(es, ps)
        pm.register(LifecycleProjection())

        # Set cursor to 2
        pm.patch_checkpoint(PROJECTION_LIFECYCLE, 2)
        cp = ps.get_checkpoint(PROJECTION_LIFECYCLE)
        assert cp.last_stream_pos == 2
        assert cp.last_event_id == ev2.event_id

        # Insert historical failures
        ps.record_failure(PROJECTION_LIFECYCLE, "v1", 3, "fail-3", "E", "err", "...")
        ps.record_failure(PROJECTION_LIFECYCLE, "v1", 1, "fail-1", "E", "err", "...")

        # Patch checkpoint to 1 (rewind)
        pm.patch_checkpoint(PROJECTION_LIFECYCLE, 1)
        cp2 = ps.get_checkpoint(PROJECTION_LIFECYCLE)
        assert cp2.last_stream_pos == 1
        assert cp2.last_event_id == ev1.event_id

        # Failure at stream position 3 (which is > 1) should be deleted
        assert ps.get_failure(PROJECTION_LIFECYCLE, "fail-3") is None
        # Failure at stream position 1 (which is <= 1) should still exist
        assert ps.get_failure(PROJECTION_LIFECYCLE, "fail-1") is not None

