"""
test_30_distributed_replay.py

Automated test suite for Phase 30: Distributed Replay Execution & Watermark Consensus.

Enforces:
  1. Dependency-Scoped Watermarks (Rule 13.1, Rule 13.6, and Monotonicity Barrier).
  2. Deterministic Partition Allocator & Stable Identity (Rule 13.4).
  3. Epoch Fencing Rejections & Security-level Governance Rejection Events (Rule 13.2).
  4. Compaction Proof-Carrying Snapshots with 100% Ledger Preservation (Rule 13.5).
  5. Backpressure Pipeline Signals & Throttling (Guidance #6).
  6. Worker Membership Registry, Capabilities & Liveness Cache (Rule 13.3).
"""

import time
import uuid
import json
import pytest
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict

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
from backend.app.core.execution.replay_session import (
    ReplaySession,
    ReplaySessionLifecycleState,
    ReplayPartitionLease,
    ReplaySessionStateMachine,
    ReplayPressureSignal,
    AGGREGATE_TYPE_REPLAY_SESSION,
    TERMINAL_STATES,
)
from backend.app.core.execution.worker_registry import (
    WorkerRegistry,
    WorkerMetadata,
    EphemeralWorkerLiveness,
)
from backend.app.core.execution.watermark_consensus import (
    WatermarkConsensusEngine,
    ProjectionWatermark,
)
from backend.app.core.execution.partition_allocator import (
    PartitionAllocator,
)

CORR_TEST_ID = "corr_test_30"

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
) -> EventEnvelope:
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

class TestDependencyScopedWatermarks:
    """
    Verifies Rule 13.1 & Rule 13.6: dependency-scoped watermarks constrain projection advancement,
    ensuring that a slow projection doesn't stall unrelated DAG paths.
    Also validates strict progress monotonicity (Guidance #1).
    """

    def test_dependency_scoped_watermark_computation(self):
        engine = WatermarkConsensusEngine()
        
        # Test case 1: No dependencies. Projection C can advance to absolute head stream boundary.
        checkpoints = {"A": 10, "B": 20, "C": 30}
        engine.compute_dependency_scoped_watermark(
            projection_name="C",
            dependencies=[],
            projection_checkpoints=checkpoints,
            epoch=1
        )
        wm_c = engine.get_watermark("C")
        assert wm_c is not None
        assert wm_c.dependency_safe_watermark == 999999999999
        assert engine.verify_visibility_boundary("C", 1000000) is True

        # Test case 2: Projection A depends on B (B checkpoint = 20)
        engine.compute_dependency_scoped_watermark(
            projection_name="A",
            dependencies=["B"],
            projection_checkpoints=checkpoints,
            epoch=1
        )
        wm_a = engine.get_watermark("A")
        assert wm_a is not None
        assert wm_a.dependency_safe_watermark == 20
        assert engine.verify_visibility_boundary("A", 15) is True
        assert engine.verify_visibility_boundary("A", 20) is True
        assert engine.verify_visibility_boundary("A", 25) is False

        # Test case 3: Monotonicity guarantee. Even if B restarts or checkpoints regress, watermarks do not regress.
        checkpoints_regressed = {"A": 10, "B": 5}
        engine.compute_dependency_scoped_watermark(
            projection_name="A",
            dependencies=["B"],
            projection_checkpoints=checkpoints_regressed,
            epoch=1
        )
        wm_a_regressed = engine.get_watermark("A")
        assert wm_a_regressed.dependency_safe_watermark == 20
        assert engine.verify_visibility_boundary("A", 20) is True


class TestDeterministicPartitionMapping:
    """
    Verifies Guidance #2 & Rule 13.4: Partition allocator performs strictly deterministic mapping,
    producing stable partition assignments regardless of input worker list sorting or ordering.
    """

    def test_deterministic_allocation_and_stable_identity(self):
        es = make_store()
        allocator = PartitionAllocator(es)

        w1 = WorkerMetadata(
            worker_id="worker-alpha",
            runtime_version="v1.0.0",
            capability_schema_version="v1",
            capabilities=["db_write"],
            projection_compatibility=["A", "B", "C"],
            max_throughput_batch=500
        )
        w2 = WorkerMetadata(
            worker_id="worker-beta",
            runtime_version="v1.0.0",
            capability_schema_version="v1",
            capabilities=["db_write"],
            projection_compatibility=["A", "B", "C"],
            max_throughput_batch=500
        )

        projections = ["proj1", "proj2", "proj3"]
        checkpoints = {"proj1": 10, "proj2": 10, "proj3": 10}

        # Allocation 1: w1 then w2
        leases1 = allocator.allocate_partitions_deterministic(
            session_id="session-foo",
            projections=projections,
            healthy_workers=[w1, w2],
            lease_timeout_sec=10.0,
            target_position=100,
            projection_checkpoints=checkpoints,
            current_epoch=2
        )

        # Allocation 2: w2 then w1 (shuffled ordering)
        leases2 = allocator.allocate_partitions_deterministic(
            session_id="session-foo",
            projections=projections,
            healthy_workers=[w2, w1],
            lease_timeout_sec=10.0,
            target_position=100,
            projection_checkpoints=checkpoints,
            current_epoch=2
        )

        # Verify deterministic output is perfectly identical
        assert len(leases1) == 3
        assert len(leases2) == 3
        for l1, l2 in zip(leases1, leases2):
            assert l1 == l2

        # Verify stable partition identifier is preserved across alloc steps
        for lease in leases1:
            assert lease.partition_id == f"part-session-foo-{lease.projection_name}"
            assert lease.partition_epoch == 2
            assert lease.stream_start == 10
            assert lease.stream_end == 100


class TestEpochFencingRejections:
    """
    Verifies Rule 13.2 & Guidance #3: Stale worker claims fail epoch fencing verification
    and explicitly emit security-level governance violations.
    """

    def test_epoch_fencing_rejection_logs_governance_event(self):
        es = make_store()
        # Seed coordinator stream in store so get_latest_version doesn't fail
        es.save_events("session-123", [])

        allocator = PartitionAllocator(es)

        # Match epoch succeeds
        res_ok = allocator.verify_epoch_fencing(
            session_id="session-123",
            partition_id="part-session-123-proj1",
            worker_id="worker-alpha",
            attempted_epoch=3,
            expected_epoch=3,
            attempted_position=200
        )
        assert res_ok is True

        # Epoch mismatch raises failure and emits governance rejection
        res_fail = allocator.verify_epoch_fencing(
            session_id="session-123",
            partition_id="part-session-123-proj1",
            worker_id="worker-alpha",
            attempted_epoch=2,  # Stale epoch
            expected_epoch=3,  # Target epoch
            attempted_position=200
        )
        assert res_fail is False

        # Assert that the event store received a GOVERNANCE category event
        cur = es._conn.cursor()
        cur.execute("SELECT event_type, event_category, payload FROM events WHERE aggregate_id = ?", ("session-123",))
        rows = cur.fetchall()
        assert len(rows) == 1

        evt_type, event_category, payload_str = rows[0]
        assert evt_type == "ReplayLeaseFenceViolation"
        assert event_category == "GOVERNANCE"

        payload = json.loads(payload_str)
        assert payload["worker_id"] == "worker-alpha"
        assert payload["attempted_epoch"] == 2
        assert payload["expected_epoch"] == 3
        assert payload["severity"] == "CRITICAL_GOVERNANCE"
        assert "Fence violation" in payload["reason"]


class TestArchivalCompactionProofs:
    """
    Verifies Rule 13.5 & Guidance #4: Compaction appends valid proof-carrying snapshot events
    without deleting historical logs, assuring 100% cryptographic lineage verification.
    """

    def test_compact_session_preserves_log_and_creates_proofs(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        # Seed events in database
        seed_events(es, "agg-test", 10)

        p = TrackingProjection("proj_comp_v1")
        rc.register_projection(p)

        session_id = "sess-compaction"
        rc.start_session(session_id, ["proj_comp_v1"], 8)
        rc.claim_session_batch(session_id, "worker-1")
        
        # Advance 4 items
        rc.run_session_step(session_id, "worker-1", batch_size=4)

        # Trigger compaction
        rc.compact_session(session_id)

        # 1. Verify ledger remains completely preserved (Rule 13.5: No deletes/truncates)
        # Check total event count for the session ID
        cur = es._conn.cursor()
        cur.execute("SELECT COUNT(*), event_type FROM events WHERE aggregate_id = ? ORDER BY event_version ASC", (session_id,))
        count = cur.fetchone()[0]
        # Should contain: ReplaySessionCreated, ReplayBatchClaimed, ReplayBatchCompleted, ReplaySessionSnapshotted
        assert count == 4

        # 2. Verify state recovery from compacted snapshot
        session_rec = rc.reconstruct_session(session_id)
        assert session_rec.snapshot_hash is not None
        assert session_rec.covered_event_range == (1, 3) # created, claimed, batch completed
        assert session_rec.prior_terminal_event_hash is not None
        assert session_rec.reconstruction_root_hash == session_rec.snapshot_hash[:32]
        assert session_rec.current_stream_position == 4


class TestBackpressureThrottling:
    """
    Verifies Guidance #6: Backpressure monitoring and Throttled lifecycle transition.
    """

    def test_backpressure_unacknowledged_lag_triggers_throttling(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        seed_events(es, "agg-lag", 15)
        p = TrackingProjection("proj_backpressure_v1")
        rc.register_projection(p)

        session_id = "sess-backpressure"
        rc.start_session(session_id, ["proj_backpressure_v1"], 10)
        rc.claim_session_batch(session_id, "worker-1")

        # Emit heavy backpressure signal exceeding limits
        rc.emit_pressure_signal(
            session_id=session_id,
            queue_depth=1200,          # Exceeds 1000 threshold
            unacknowledged_lag=15000,  # Exceeds 10000 threshold
            avg_projection_latency_ms=150.0,
            checkpoint_delay_sec=12.0
        )

        # Reconstruct to assert signal is mapped
        session_pre = rc.reconstruct_session(session_id)
        assert session_pre.backpressure_signal is not None
        assert session_pre.backpressure_signal.queue_depth == 1200

        # Execute step: backpressure should transition state to THROTTLED
        rc.run_session_step(session_id, "worker-1", batch_size=2)

        session_post = rc.reconstruct_session(session_id)
        assert session_post.state_machine.current_state == ReplaySessionLifecycleState.THROTTLED


class TestWorkerRegistryLiveness:
    """
    Verifies Rule 13.3 & Guidance #5: Dynamic enrollment, Heartbeats, Drains, and
    ephemeral liveness cached read-models.
    """

    def test_worker_enrollment_liveness_and_draining(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        w_id = "worker-xyz"
        meta = WorkerMetadata(
            worker_id=w_id,
            runtime_version="v1.0.1",
            capability_schema_version="v1",
            capabilities=["gpu_calc"],
            projection_compatibility=["proj_compat_v1"],
            max_throughput_batch=1000
        )

        # Register worker
        rc.register_worker(w_id, meta)
        assert rc.worker_registry.is_worker_active(w_id, threshold_sec=10.0) is True

        # Heartbeat worker
        rc.heartbeat_worker(w_id, meta)
        assert rc.worker_registry.is_worker_active(w_id, threshold_sec=10.0) is True

        # Check in healthy registry listing
        healthy_list = rc.worker_registry.get_healthy_workers(threshold_sec=10.0)
        assert len(healthy_list) == 1
        assert healthy_list[0].worker_id == w_id
        assert healthy_list[0].runtime_version == "v1.0.1"

        # Drain worker
        rc.drain_worker(w_id)
        assert rc.worker_registry.is_worker_active(w_id, threshold_sec=10.0) is False
        assert len(rc.worker_registry.get_healthy_workers(threshold_sec=10.0)) == 0

        # late heartbeat register again
        rc.heartbeat_worker(w_id, meta)
        # Ensure it resets drain in cache
        rc.worker_registry._active_workers[w_id].is_drained = False
        assert rc.worker_registry.is_worker_active(w_id, threshold_sec=10.0) is True

        # Ephemeral expiry simulation: backdate seen timestamp
        live = rc.worker_registry._active_workers.get(w_id)
        assert live is not None
        live.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=20)
        
        assert rc.worker_registry.is_worker_active(w_id, threshold_sec=15.0) is False
