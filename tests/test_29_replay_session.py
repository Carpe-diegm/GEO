"""
test_29_replay_session.py

Automated test suite for Phase 29: Event-Sourced ReplaySession Runtime Engine.

Coverage:
  1. State Machine Reducer: Validates illegal transitions throw errors, and correct states apply.
  2. Reconstruct Session from History: Replays events to verify hash-chain checks and gap validations.
  3. Worker Leases and Timeouts: Asserts heartbeats reset timers, expired leases raise errors on claims.
  4. Monotonicity Enforcement: Asserts stream regression or exceeding target throws ValueError.
  5. Exclusivity Overlap: Asserts launching overlapping projection sessions raises a strict governance exception.
  6. Crash Recovery & Resumption: Seeds session, runs step, simulates coordinator crash, reconstructs,
     and resumes exactly from the last batch boundary checkpoint.
"""

import time
import uuid
import json
import pytest
from datetime import datetime, timedelta, timezone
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
from backend.app.core.execution.replay_session import (
    ReplaySession,
    ReplaySessionLifecycleState,
    ReplayPartitionLease,
    ReplaySessionStateMachine,
    AGGREGATE_TYPE_REPLAY_SESSION,
    TERMINAL_STATES,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

CORR_TEST_ID = "corr_test_29"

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

class TestReplaySessionStateMachine:
    def test_state_machine_valid_transitions(self):
        # CREATED -> SCHEDULED -> RUNNING -> THROTTLED -> RUNNING -> COMPLETED
        sm = ReplaySessionStateMachine(initial_state=ReplaySessionLifecycleState.CREATED, session_id="test_sm")
        assert sm.current_state == ReplaySessionLifecycleState.CREATED

        sm.transition(ReplaySessionLifecycleState.SCHEDULED)
        assert sm.current_state == ReplaySessionLifecycleState.SCHEDULED

        sm.transition(ReplaySessionLifecycleState.RUNNING)
        assert sm.current_state == ReplaySessionLifecycleState.RUNNING

        sm.transition(ReplaySessionLifecycleState.THROTTLED)
        assert sm.current_state == ReplaySessionLifecycleState.THROTTLED

        sm.transition(ReplaySessionLifecycleState.RUNNING)
        assert sm.current_state == ReplaySessionLifecycleState.RUNNING

        sm.transition(ReplaySessionLifecycleState.COMPLETED)
        assert sm.current_state == ReplaySessionLifecycleState.COMPLETED

    def test_state_machine_invalid_transitions_raise_value_error(self):
        sm = ReplaySessionStateMachine(initial_state=ReplaySessionLifecycleState.CREATED, session_id="test_sm")
        
        # Illegal directly from CREATED to COMPLETED
        with pytest.raises(ValueError, match="Illegal ReplaySession transition"):
            sm.transition(ReplaySessionLifecycleState.COMPLETED)

        # Transition to RUNNING
        sm.transition(ReplaySessionLifecycleState.RUNNING)

        # Transition to FAILED (Allowed from RUNNING)
        sm.transition(ReplaySessionLifecycleState.FAILED)

        # From terminal state FAILED, no further transitions are allowed
        with pytest.raises(ValueError, match="Illegal ReplaySession transition"):
            sm.transition(ReplaySessionLifecycleState.RUNNING)


class TestReplaySessionAggregateReconstruction:
    def test_reconstruct_from_history(self):
        session_id = "sess_reconstruct"
        
        # Build standard sequence of events manually
        e1 = build_event(
            event_type="ReplaySessionCreated",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=1,
            payload={
                "projection_set": ["proj_x"],
                "start_stream_position": 0,
                "target_stream_position": 10,
                "heartbeat_interval_sec": 5.0,
                "lease_timeout_sec": 15.0,
            },
            previous_event_hash=GENESIS_HASH,
        )

        e2 = build_event(
            event_type="ReplayBatchClaimed",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=2,
            payload={
                "claimed_by_worker": "worker_abc",
                "session_epoch": 2,
                "claimed_partitions": [
                    {
                        "projection_name": "proj_x",
                        "stream_start": 0,
                        "stream_end": 10,
                        "claimed_by_worker": "worker_abc",
                        "lease_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat(),
                        "checkpoint_pos": 0,
                    }
                ],
            },
            previous_event_hash=e1.event_hash,
        )

        e3 = build_event(
            event_type="ReplayWorkerHeartbeat",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=3,
            payload={
                "worker_id": "worker_abc",
                "session_epoch": 2,
                "heartbeat_at": datetime.now(timezone.utc).isoformat(),
            },
            previous_event_hash=e2.event_hash,
        )

        # Reconstruct
        session = ReplaySession.reconstruct_from_history([e1, e2, e3])
        assert session.session_id == session_id
        assert session.version == 3
        assert session.state_machine.current_state == ReplaySessionLifecycleState.RUNNING
        assert session.session_epoch == 2
        assert session.claimed_by_worker == "worker_abc"
        assert len(session.claimed_partitions) == 1
        assert session.claimed_partitions[0].projection_name == "proj_x"

    def test_reconstruct_invalid_sequence_raises(self):
        session_id = "sess_invalid_seq"
        e1 = build_event(
            event_type="ReplaySessionCreated",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=1,
            payload={
                "projection_set": ["proj_x"],
                "start_stream_position": 0,
                "target_stream_position": 10,
            },
            previous_event_hash=GENESIS_HASH,
        )

        e2_gap = build_event(
            event_type="ReplaySessionScheduled",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=3,  # GAP version 3 instead of 2!
            payload={},
            previous_event_hash=e1.event_hash,
        )

        with pytest.raises(ValueError, match="Session version sequence gap"):
            ReplaySession.reconstruct_from_history([e1, e2_gap])

        e2_bad_hash = build_event(
            event_type="ReplaySessionScheduled",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=2,
            payload={},
            previous_event_hash="wrong_hash_val",
        )

        with pytest.raises(ValueError, match="Session hash chain broken"):
            ReplaySession.reconstruct_from_history([e1, e2_bad_hash])


class TestReplayWorkerLeasesAndHeartbeats:
    def test_worker_lease_claiming_and_heartbeats(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        p = TrackingProjection("proj_lease_v1")
        rc.register_projection(p)

        session_id = "sess_lease_test"
        # Start a replay session targeting up to stream position 10
        session = rc.start_session(
            session_id=session_id,
            projection_set=["proj_lease_v1"],
            target_stream_position=10,
            heartbeat_interval_sec=5.0,
            lease_timeout_sec=15.0,
        )

        assert session.state_machine.current_state == ReplaySessionLifecycleState.CREATED
        assert session.session_epoch == 1

        # Claim the batch by worker_1
        session = rc.claim_session_batch(session_id, "worker_1")
        assert session.state_machine.current_state == ReplaySessionLifecycleState.RUNNING
        assert session.claimed_by_worker == "worker_1"
        assert session.session_epoch == 2
        assert len(session.claimed_partitions) == 1
        assert session.claimed_partitions[0].claimed_by_worker == "worker_1"

        # Heartbeat from worker_1 should succeed
        rc.heartbeat_session(session_id, "worker_1")
        session = rc.reconstruct_session(session_id)
        assert session.last_heartbeat_at is not None

        # Heartbeat from another worker should raise ValueError
        with pytest.raises(ValueError, match="Rule 12.2 Lease Violation: Heartbeat from non-claiming worker"):
            rc.heartbeat_session(session_id, "worker_2")

        # Claiming from another worker when active lease unexpired should fail
        with pytest.raises(ValueError, match="Rule 12.2 Lease Violation: Lease is actively claimed by another worker"):
            rc.claim_session_batch(session_id, "worker_2")

    def test_expired_lease_claim_allows_epoch_bump(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        p = TrackingProjection("proj_expiry_v1")
        rc.register_projection(p)

        session_id = "sess_expiry_test"
        # Start a replay session with extremely short lease timeout for testing (0.01 seconds)
        session = rc.start_session(
            session_id=session_id,
            projection_set=["proj_expiry_v1"],
            target_stream_position=10,
            heartbeat_interval_sec=5.0,
            lease_timeout_sec=0.01,
        )

        session = rc.claim_session_batch(session_id, "worker_1")
        assert session.session_epoch == 2

        # Manually write a heartbeat event representing past expiration time
        expired_time = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat()
        
        # Override last_heartbeat_at in the system event
        payload = {
            "worker_id": "worker_1",
            "session_epoch": 2,
            "heartbeat_at": expired_time,
        }
        rc._emit_session_event(
            session_id=session_id,
            event_type="ReplayWorkerHeartbeat",
            payload=payload,
            version=session.version + 1,
            prev_hash=session.last_event_hash,
        )

        # Now worker_2 claims the session since it's expired
        session = rc.claim_session_batch(session_id, "worker_2")
        assert session.claimed_by_worker == "worker_2"
        # Verifies session_epoch incremented (Recommendation #3: Session Epochs)
        assert session.session_epoch == 4  # (started 1, claimed 2, heartbeat 3, claimed 4)


class TestReplayMonotonicityEnforcement:
    def test_monotonicity_regression_raises_value_error(self):
        session_id = "sess_mono_test"
        
        # 1. Created Event
        e1 = build_event(
            event_type="ReplaySessionCreated",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=1,
            payload={
                "projection_set": ["proj_y"],
                "start_stream_position": 5,  # Started at 5
                "target_stream_position": 10,
            },
            previous_event_hash=GENESIS_HASH,
        )

        # 2. Claimed Event
        e2 = build_event(
            event_type="ReplayBatchClaimed",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=2,
            payload={
                "claimed_by_worker": "worker_abc",
                "session_epoch": 2,
                "claimed_partitions": [
                    {
                        "projection_name": "proj_y",
                        "stream_start": 5,
                        "stream_end": 10,
                        "claimed_by_worker": "worker_abc",
                        "lease_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat(),
                        "checkpoint_pos": 5,
                    }
                ],
            },
            previous_event_hash=e1.event_hash,
        )

        # 3. Monotonicity regression: try to complete batch claiming checkpoint_pos = 4 (regressing from 5!)
        e3_regress = build_event(
            event_type="ReplayBatchCompleted",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=3,
            payload={
                "worker_id": "worker_abc",
                "session_epoch": 2,
                "results": {
                    "proj_y": {
                        "last_stream_pos": 4,  # Regression!
                    }
                },
            },
            previous_event_hash=e2.event_hash,
        )

        # The reducer should raise ValueError (Rule 12.4 compliance)
        with pytest.raises(ValueError, match="Replay Monotonicity Law violation: stream position regression prohibited"):
            ReplaySession.reconstruct_from_history([e1, e2, e3_regress])

    def test_monotonicity_exceeding_target_raises(self):
        session_id = "sess_mono_exceed"
        e1 = build_event(
            event_type="ReplaySessionCreated",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=1,
            payload={
                "projection_set": ["proj_z"],
                "start_stream_position": 0,
                "target_stream_position": 10,  # Target is 10
            },
            previous_event_hash=GENESIS_HASH,
        )

        e2 = build_event(
            event_type="ReplayBatchClaimed",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=2,
            payload={
                "claimed_by_worker": "worker_abc",
                "session_epoch": 2,
                "claimed_partitions": [
                    {
                        "projection_name": "proj_z",
                        "stream_start": 0,
                        "stream_end": 10,
                        "claimed_by_worker": "worker_abc",
                        "lease_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat(),
                        "checkpoint_pos": 0,
                    }
                ],
            },
            previous_event_hash=e1.event_hash,
        )

        e3_exceed = build_event(
            event_type="ReplayBatchCompleted",
            event_category="SYSTEM",
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=3,
            payload={
                "worker_id": "worker_abc",
                "session_epoch": 2,
                "results": {
                    "proj_z": {
                        "last_stream_pos": 11,  # Exceeds target 10!
                    }
                },
            },
            previous_event_hash=e2.event_hash,
        )

        with pytest.raises(ValueError, match="Replay progression cannot exceed targeted stream position"):
            ReplaySession.reconstruct_from_history([e1, e2, e3_exceed])


class TestExclusivityOverlap:
    def test_exclusivity_overlap_raises_governance_exception(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc = ReplayCoordinator(es, ps, pm)

        p1 = TrackingProjection("proj_common_v1")
        p2 = TrackingProjection("proj_isolated_v1")
        p3 = TrackingProjection("proj_another_v1")
        rc.register_projection(p1)
        rc.register_projection(p2)
        rc.register_projection(p3)

        # Start first session replaying both common and isolated projections
        rc.start_session("session_1", ["proj_common_v1", "proj_isolated_v1"], 10)

        # Starting a second session replaying an overlapping projection sets ("proj_common_v1") must raise exception (Rule 12.3)
        with pytest.raises(ValueError, match="Rule 12.3 Exclusivity Violation"):
            rc.start_session("session_2", ["proj_common_v1"], 10)

        # Starting a second session with completely separate, non-overlapping projections should succeed!
        rc.start_session("session_3", ["proj_another_v1"], 10)


class TestCrashRecoveryResumption:
    def test_crash_recovery_resumes_exactly_from_last_logged_batch_checkpoint(self):
        es = make_store()
        ps = make_proj_store()
        pm = ProjectionManager(es, ps)
        rc1 = ReplayCoordinator(es, ps, pm)

        # 1. Seed events in EventStore
        agg_id = "agg_resumption"
        seed_events(es, agg_id, count=10)

        p = TrackingProjection("proj_res_v1")
        rc1.register_projection(p)

        # Checkpoints initial state
        assert ps.get_checkpoint("proj_res_v1") is None

        # 2. Start a replay session up to stream position 8
        session_id = "sess_resumption_test"
        rc1.start_session(session_id, ["proj_res_v1"], 8)
        rc1.claim_session_batch(session_id, "worker_1")

        # Process exactly one step with batch_size=4
        results = rc1.run_session_step(session_id, "worker_1", batch_size=4)
        assert results["proj_res_v1"].events_processed == 4
        
        # Verify checkpoint is exactly 4
        cp = ps.get_checkpoint("proj_res_v1")
        assert cp.last_stream_pos == 4

        # Verify state inside aggregate reconstructed
        session_rec = rc1.reconstruct_session(session_id)
        assert session_rec.current_stream_position == 4
        assert session_rec.state_machine.current_state == ReplaySessionLifecycleState.RUNNING

        # 3. Simulate coordinator crash: Instantiate a completely new ReplayCoordinator
        # using the same databases (EventStore and ProjectionStore)
        rc2 = ReplayCoordinator(es, ps, pm)

        # Reconstruct from ledger
        session_resumed = rc2.reconstruct_session(session_id)
        # Ensure it has exactly the same progress
        assert session_resumed.session_id == session_id
        assert session_resumed.current_stream_position == 4
        assert session_resumed.target_stream_position == 8
        assert session_resumed.claimed_by_worker == "worker_1"

        # 4. Continue execution with the new coordinator (resuming exactly from pos 4!)
        # The next step should process 4 more events to reach target 8
        results_final = rc2.run_session_step(session_id, "worker_1", batch_size=4)
        assert results_final["proj_res_v1"].events_processed == 4

        # Check final checkpoint matches target
        cp_final = ps.get_checkpoint("proj_res_v1")
        assert cp_final.last_stream_pos == 8

        # Reconstruction after completion
        sess_completed = rc2.reconstruct_session(session_id)
        assert sess_completed.state_machine.current_state == ReplaySessionLifecycleState.COMPLETED
        assert sess_completed.current_stream_position == 8
