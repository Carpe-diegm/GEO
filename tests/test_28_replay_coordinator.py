"""
test_28_replay_coordinator.py

Automated test suite for the Phase 28 Replay Coordinator & Audits infrastructure.

Coverage:
  1. DAG Cycle Checking: cyclic dependency graphs raise ProjectionDependencyCycleError
     and write a ProjectionDependencyCycleDetected SYSTEM event to the ledger.
  2. Topological Scheduled Advancement: projections run in topological sequence and
     dependent projections are constrained by their upstream dependencies.
  3. Causal Audit Trails for Repairs: skip_event, retry_dead_letter, and patch_checkpoint
     write fully-linked SYSTEM events containing causation_id, correlation_id, etc.
  4. Deterministic Throttling boundaries: verify batch-window cursor checkpoints
     and sleep throttle trigger emitting ReplayThrottleApplied.
  5. Double-Buffered Hot-Swap Migration: shadow catch-up completes, pointers swap
     atomically without downtime, and old projections get retired cleanly.
"""

import time
import uuid
import pytest
from typing import Optional, List

from backend.app.core.execution.event_store import (
    EventStore,
    build_event,
    GENESIS_HASH,
    EVENT_CATEGORY_DOMAIN,
    EVENT_CATEGORY_SYSTEM,
    AGGREGATE_TYPE_EXECUTION,
    EventEnvelope,
)
from backend.app.core.execution.projection_manager import (
    ProjectionStore,
    ProjectionCheckpoint,
    BaseProjection,
    ProjectionManager,
)
from backend.app.core.execution.replay_coordinator import (
    ReplayCoordinator,
    ProjectionDependencyCycleError,
    ReplayWatermark,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

CORR_TEST_ID = "corr_test_28"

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
        correlation_id=CORR_TEST_ID,
        causation_id=str(uuid.uuid4()),
    )

def seed_events(store: EventStore, agg_id: str, count: int = 5) -> List[EventEnvelope]:
    events = []
    prev = GENESIS_HASH
    for i in range(1, count + 1):
        ev = make_event("EventA", agg_id, i, prev, {"seq": i})
        store.save_events(agg_id, [ev])
        prev = ev.event_hash
        events.append(ev)
    return events

# ---------------------------------------------------------------------------
# Test Projections
# ---------------------------------------------------------------------------

class TrackingProjection(BaseProjection):
    """Simple projection that records processed event ids and versions."""
    def __init__(self, name: str, schema_version: str = "v1", instance_id: Optional[str] = None):
        super().__init__(instance_id)
        self.name = name
        self.schema_version = schema_version
        self.processed_events = []
        self.rebuilt = False

    def handle(self, event: EventEnvelope, stream_position: int) -> None:
        self.processed_events.append((event.event_id, stream_position))

    def rebuild(self) -> None:
        self.processed_events = []
        self.rebuilt = True

    def get_state(self) -> dict:
        return {"events": self.processed_events, "rebuilt": self.rebuilt}

# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------

class TestReplayCoordinatorCycles:
    def test_cycle_detection_raises_and_emits_event(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        p_a = TrackingProjection("proj_a_v1")
        p_b = TrackingProjection("proj_b_v1")
        p_c = TrackingProjection("proj_c_v1")

        # Create cycle: A -> B -> C -> A
        rc.register_projection(p_a, dependencies=["proj_b_v1"])
        rc.register_projection(p_b, dependencies=["proj_c_v1"])
        rc.register_projection(p_c, dependencies=["proj_a_v1"])

        with pytest.raises(ProjectionDependencyCycleError) as exc_info:
            rc.get_topological_order()

        assert "Dependency cycle detected" in str(exc_info.value)

        # Verify that a ProjectionDependencyCycleDetected SYSTEM event was logged
        cur = es._conn.cursor()
        cur.execute("SELECT event_type, payload FROM events WHERE aggregate_id = 'replay_coordinator'")
        rows = cur.fetchall()
        assert len(rows) > 0
        event_types = [r[0] for r in rows]
        assert "ProjectionDependencyCycleDetected" in event_types


class TestReplayCoordinatorTopologicalAdvance:
    def test_topological_advance_respects_upstream_limits(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        # seed 3 events
        agg_id = "agg_top"
        events = seed_events(es, agg_id, count=3)

        # ProjA has no dependencies. ProjB depends on ProjA.
        # ProjB can only advance up to the position ProjA has reached.
        p_a = TrackingProjection("proj_a_v1")
        p_b = TrackingProjection("proj_b_v1")

        rc.register_projection(p_a, dependencies=[])
        rc.register_projection(p_b, dependencies=["proj_a_v1"])

        # Let's manually set checkpoint of ProjA to stream_position = 2
        cp_a = ProjectionCheckpoint(projection_name="proj_a_v1", schema_version="v1", last_stream_pos=2)
        ps.save_checkpoint(cp_a)

        # Advance ProjB. It depends on ProjA (which is at pos 2), so it should only advance up to pos 2,
        # even though the event store has 3 events!
        results = rc.advance_ordered()

        # Check results
        assert results["proj_a_v1"].events_processed == 1  # advanced from 2 to 3
        assert results["proj_b_v1"].events_processed == 2  # advanced from 0 to 2 (stopped at ProjA's old position 2!)

        # Verify checkpoints
        cp_a_updated = ps.get_checkpoint("proj_a_v1")
        cp_b_updated = ps.get_checkpoint("proj_b_v1")
        assert cp_a_updated.last_stream_pos == 3
        assert cp_b_updated.last_stream_pos == 2

        # Verify batch start and complete events are written
        cur = es._conn.cursor()
        cur.execute("SELECT event_type FROM events WHERE aggregate_id = 'replay_coordinator'")
        event_types = [r[0] for r in cur.fetchall()]
        assert "ReplayBatchStarted" in event_types
        assert "ReplayBatchCompleted" in event_types


class TestReplayCoordinatorCausalRepairs:
    def test_operator_repairs_emit_causally_linked_system_events(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        # Seed event
        agg_id = "agg_repair"
        events = seed_events(es, agg_id, count=1)
        target_event = events[0]

        p = TrackingProjection("proj_repair_v1")
        rc.register_projection(p)

        # 1. Test skip_event
        pm.skip_event("proj_repair_v1", target_event.event_id)

        # Verify ProjectionEventSkipped system event was emitted causally linked
        cur = es._conn.cursor()
        cur.execute(
            "SELECT event_type, causation_id, correlation_id, payload FROM events WHERE aggregate_id = 'proj_repair_v1'"
        )
        rows = cur.fetchall()
        assert len(rows) > 0
        
        # Check skipped event
        skip_event_row = [r for r in rows if r[0] == "ProjectionEventSkipped"][0]
        assert skip_event_row[1] == target_event.event_id
        assert skip_event_row[2] == target_event.correlation_id
        
        payload = json.loads(skip_event_row[3])
        assert payload["target_event_id"] == target_event.event_id
        assert payload["target_stream_position"] == 1
        assert payload["instance_id"] == p.instance_id

        # 2. Test retry_dead_letter
        # Let's seed failure first to make sure retry doesn't raise
        ps.record_failure("proj_repair_v1", "v1", 1, target_event.event_id, "EventA", "err", "trace")
        pm.retry_dead_letter("proj_repair_v1", target_event.event_id)

        cur.execute(
            "SELECT event_type, causation_id, correlation_id, payload FROM events WHERE aggregate_id = 'proj_repair_v1'"
        )
        rows = cur.fetchall()
        retry_event_row = [r for r in rows if r[0] == "ProjectionDeadLetterRetried"][0]
        assert retry_event_row[1] == target_event.event_id
        assert retry_event_row[2] == target_event.correlation_id
        
        payload_retry = json.loads(retry_event_row[3])
        assert payload_retry["target_event_id"] == target_event.event_id
        assert payload_retry["target_stream_position"] == 1

        # 3. Test patch_checkpoint
        pm.patch_checkpoint("proj_repair_v1", 1)
        cur.execute(
            "SELECT event_type, causation_id, correlation_id, payload FROM events WHERE aggregate_id = 'proj_repair_v1'"
        )
        rows = cur.fetchall()
        patch_event_row = [r for r in rows if r[0] == "ProjectionCheckpointPatched"][0]
        assert patch_event_row[1] == target_event.event_id
        assert patch_event_row[2] == target_event.correlation_id

        payload_patch = json.loads(patch_event_row[3])
        assert payload_patch["target_event_id"] == target_event.event_id
        assert payload_patch["target_stream_position"] == 1


class TestReplayCoordinatorDoubleBufferedMigration:
    def test_migration_performs_double_buffered_swap_and_retirement(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        # seed 4 events
        agg_id = "agg_mig"
        events = seed_events(es, agg_id, count=4)

        # Register old active projection version 1
        p_v1 = TrackingProjection("proj_logical_v1", schema_version="v1")
        rc.register_projection(p_v1, logical_alias="proj_logical")

        # Advance old version fully
        rc.advance_ordered()
        assert rc.active_registry["proj_logical"] == "proj_logical_v1"
        assert rc.get_active_projection("proj_logical") == p_v1

        # Instantiate new shadow projection version 2
        p_v2 = TrackingProjection("proj_logical_v2", schema_version="v2")

        # Migrate logic. Set small batch size (2) and throttle to exercise deterministic throttling
        rc.migrate_projection("proj_logical", p_v2, batch_size=2, throttle_sec=0.001)

        # Assert logical pointer swapped atomically
        assert rc.active_registry["proj_logical"] == "proj_logical_v2"
        assert rc.get_active_projection("proj_logical") == p_v2

        # Assert old projection got retired and removed from registry/dependencies
        assert "proj_logical_v1" not in rc.dependencies
        assert pm.get_projection("proj_logical_v1") is None

        # Verify shadow projection caught up all 4 events
        cp_v2 = ps.get_checkpoint("proj_logical_v2")
        assert cp_v2.last_stream_pos == 4

        # Verify system event trail for hot swap
        cur = es._conn.cursor()
        cur.execute("SELECT event_type, payload FROM events WHERE aggregate_id = 'replay_coordinator'")
        rows = cur.fetchall()
        event_types = [r[0] for r in rows]
        assert "ProjectionHotSwapStarted" in event_types
        assert "ProjectionHotSwapCompleted" in event_types
        assert "ReplayThrottleApplied" in event_types

        # Verify payload details
        start_payload = json.loads([r[1] for r in rows if r[0] == "ProjectionHotSwapStarted"][0])
        assert start_payload["logical_alias"] == "proj_logical"
        assert start_payload["old_instance"]["projection_name"] == "proj_logical_v1"
        assert start_payload["new_instance"]["projection_name"] == "proj_logical_v2"

        comp_payload = json.loads([r[1] for r in rows if r[0] == "ProjectionHotSwapCompleted"][0])
        assert comp_payload["logical_alias"] == "proj_logical"
        assert comp_payload["new_projection_name"] == "proj_logical_v2"
        assert comp_payload["final_stream_pos"] == 4
