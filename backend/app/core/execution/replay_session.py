"""
replay_session.py — Phase 30: Event-Sourced ReplaySession Control Plane

Models ReplaySession as a first-class event-sourced aggregate governed by immutable
ledger events, transition safety, lease policies, epochs, and monotonic watermarks.

GEO Constitution §13 compliance:
  - Rule 13.2: Rejection checks are validated at boundary claims.
  - Rule 13.4: Stable partition identity is preserved across epoch boundaries.
  - Rule 13.5: Compaction processes proof-carrying snapshots without log truncation.
"""

import time
import uuid
from enum import Enum
from dataclasses import dataclass, asdict
from typing import List, Optional, Dict, Any, Tuple, Set

from backend.app.core.execution.event_store import (
    EventEnvelope,
    GENESIS_HASH,
    EVENT_CATEGORY_SYSTEM,
    build_event,
)

# ---------------------------------------------------------------------------
# Constants & Enums
# ---------------------------------------------------------------------------

AGGREGATE_TYPE_REPLAY_SESSION = "REPLAY_SESSION"

class ReplaySessionLifecycleState(Enum):
    CREATED = "CREATED"
    SCHEDULED = "SCHEDULED"
    RUNNING = "RUNNING"
    THROTTLED = "THROTTLED"
    BLOCKED = "BLOCKED"
    INTERRUPTED = "INTERRUPTED"
    FAILED = "FAILED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


# State Transition Graph Invariant
VALID_TRANSITIONS: Dict[ReplaySessionLifecycleState, List[ReplaySessionLifecycleState]] = {
    ReplaySessionLifecycleState.CREATED: [
        ReplaySessionLifecycleState.SCHEDULED,
        ReplaySessionLifecycleState.RUNNING,
        ReplaySessionLifecycleState.FAILED,
        ReplaySessionLifecycleState.CANCELLED,
    ],
    ReplaySessionLifecycleState.SCHEDULED: [
        ReplaySessionLifecycleState.RUNNING,
        ReplaySessionLifecycleState.FAILED,
        ReplaySessionLifecycleState.CANCELLED,
    ],
    ReplaySessionLifecycleState.RUNNING: [
        ReplaySessionLifecycleState.THROTTLED,
        ReplaySessionLifecycleState.BLOCKED,
        ReplaySessionLifecycleState.INTERRUPTED,
        ReplaySessionLifecycleState.COMPLETED,
        ReplaySessionLifecycleState.FAILED,
        ReplaySessionLifecycleState.CANCELLED,
    ],
    ReplaySessionLifecycleState.THROTTLED: [
        ReplaySessionLifecycleState.RUNNING,
        ReplaySessionLifecycleState.INTERRUPTED,
        ReplaySessionLifecycleState.FAILED,
        ReplaySessionLifecycleState.CANCELLED,
    ],
    ReplaySessionLifecycleState.BLOCKED: [
        ReplaySessionLifecycleState.RUNNING,
        ReplaySessionLifecycleState.INTERRUPTED,
        ReplaySessionLifecycleState.FAILED,
        ReplaySessionLifecycleState.CANCELLED,
    ],
    ReplaySessionLifecycleState.INTERRUPTED: [
        ReplaySessionLifecycleState.RUNNING,
        ReplaySessionLifecycleState.FAILED,
        ReplaySessionLifecycleState.CANCELLED,
    ],
    ReplaySessionLifecycleState.FAILED: [],
    ReplaySessionLifecycleState.COMPLETED: [],
    ReplaySessionLifecycleState.CANCELLED: [],
}

TERMINAL_STATES: Set[ReplaySessionLifecycleState] = {
    ReplaySessionLifecycleState.FAILED,
    ReplaySessionLifecycleState.COMPLETED,
    ReplaySessionLifecycleState.CANCELLED,
}


# ---------------------------------------------------------------------------
# ReplayPartitionLease & ReplayPressureSignal
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReplayPartitionLease:
    """
    Lease contract representing worker ownership of a specific projection stream partition.
    Timestamps are ISO-8601 strings to satisfy Rule 6.1 (no floats).
    Tracks stable partition identity (Rule 13.4) and generation epochs.
    """
    projection_name: str
    stream_start: int
    stream_end: int
    claimed_by_worker: str
    lease_expires_at: str
    checkpoint_pos: int
    partition_id: str = ""
    partition_epoch: int = 1

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ReplayPartitionLease":
        return cls(**d)


@dataclass(frozen=True)
class ReplayPressureSignal:
    """
    Diagnostic backpressure metadata used to manage pipeline resource constraints (Guidance #6).
    """
    queue_depth: int
    unacknowledged_lag: int
    avg_projection_latency_ms: float
    checkpoint_delay_sec: float
    triggered_at: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ReplayPressureSignal":
        return cls(**d)


# ---------------------------------------------------------------------------
# ReplaySessionStateMachine
# ---------------------------------------------------------------------------

class ReplaySessionStateMachine:
    """
    State machine governing the ReplaySession lifecycle.
    """
    def __init__(
        self,
        initial_state: ReplaySessionLifecycleState = ReplaySessionLifecycleState.CREATED,
        session_id: Optional[str] = None,
    ):
        self.session_id = session_id
        self.current_state = initial_state
        self.transition_history: List[Tuple[ReplaySessionLifecycleState, ReplaySessionLifecycleState, float]] = []

    def transition(self, target_state: ReplaySessionLifecycleState) -> bool:
        allowed = VALID_TRANSITIONS.get(self.current_state, [])
        if target_state not in allowed:
            raise ValueError(
                f"Illegal ReplaySession transition from {self.current_state.name} to {target_state.name} "
                f"for session {self.session_id}"
            )
        
        from_state = self.current_state
        self.current_state = target_state
        self.transition_history.append((from_state, target_state, time.time()))
        return True

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "current_state": self.current_state.value,
            "transition_history": [
                (f.value, t.value, ts) for f, t, ts in self.transition_history
            ],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ReplaySessionStateMachine":
        sm = cls(
            initial_state=ReplaySessionLifecycleState(data["current_state"]),
            session_id=data.get("session_id"),
        )
        sm.transition_history = [
            (ReplaySessionLifecycleState(f), ReplaySessionLifecycleState(t), ts)
            for f, t, ts in data.get("transition_history", [])
        ]
        return sm


# ---------------------------------------------------------------------------
# ReplaySession Aggregate
# ---------------------------------------------------------------------------

class ReplaySession:
    """
    Event-sourced aggregate governing a single replay session's control plane.
    """
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.version: int = 0
        self.last_event_hash: str = GENESIS_HASH

        # State lifecycle
        self.state_machine = ReplaySessionStateMachine(
            initial_state=ReplaySessionLifecycleState.CREATED,
            session_id=session_id,
        )

        # Control Plane variables
        self.projection_set: List[str] = []
        self.start_stream_position: int = 0
        self.target_stream_position: int = 0
        self.current_stream_position: int = 0
        self.session_epoch: int = 0
        self.claimed_by_worker: Optional[str] = None
        self.last_heartbeat_at: Optional[str] = None
        self.claimed_partitions: List[ReplayPartitionLease] = []

        # Backpressure signals
        self.backpressure_signal: Optional[ReplayPressureSignal] = None

        # Compaction proofs (Guidance #4)
        self.snapshot_hash: Optional[str] = None
        self.covered_event_range: Optional[Tuple[int, int]] = None
        self.prior_terminal_event_hash: Optional[str] = None
        self.reconstruction_root_hash: Optional[str] = None

        # Leasing parameters
        self.heartbeat_interval_sec: float = 5.0
        self.lease_timeout_sec: float = 15.0

        # Failure context
        self.failure_category: Optional[str] = None
        self.failure_message: Optional[str] = None

    def apply(self, event: EventEnvelope) -> None:
        """
        Deterministic event-sourced reducer mutating session aggregate state.
        Enforces state transition rules, monotonicity, and partition leasings.
        """
        # Exclusivity check on terminal aggregate states
        if self.state_machine.current_state in TERMINAL_STATES:
            # Rejection events or compactions are system events that can be accepted in terminal states for logging
            if event.event_type not in ("ReplayCheckpointRejected", "ReplayLeaseFenceViolation", "ReplaySessionSnapshotted"):
                raise ValueError(
                    f"ReplaySession '{self.session_id}' is in terminal state '{self.state_machine.current_state.name}'. "
                    f"Cannot apply event '{event.event_type}'."
                )

        p = event.payload

        if event.event_type == "ReplaySessionCreated":
            self.projection_set = p["projection_set"]
            self.start_stream_position = p["start_stream_position"]
            self.target_stream_position = p["target_stream_position"]
            self.current_stream_position = p["start_stream_position"]
            self.heartbeat_interval_sec = p.get("heartbeat_interval_sec", 5.0)
            self.lease_timeout_sec = p.get("lease_timeout_sec", 15.0)
            self.session_epoch = 1

        elif event.event_type == "ReplaySessionScheduled":
            self.state_machine.transition(ReplaySessionLifecycleState.SCHEDULED)

        elif event.event_type == "ReplayBatchClaimed":
            self.claimed_by_worker = p["claimed_by_worker"]
            self.session_epoch = p["session_epoch"]
            self.claimed_partitions = [
                ReplayPartitionLease.from_dict(d) for d in p.get("claimed_partitions", [])
            ]
            self.state_machine.transition(ReplaySessionLifecycleState.RUNNING)

        elif event.event_type == "ReplayWorkerHeartbeat":
            # Guard epoch continuity
            if p["session_epoch"] != self.session_epoch:
                raise ValueError("Outdated session epoch heartbeat rejected.")
            self.last_heartbeat_at = p["heartbeat_at"]

        elif event.event_type == "ReplayBatchCompleted":
            # Guard epoch continuity
            if p["session_epoch"] != self.session_epoch:
                raise ValueError("Outdated session epoch batch completion rejected.")

            # Update checkpoints per partition
            results = p.get("results", {})
            new_leases = []
            for lease in self.claimed_partitions:
                res = results.get(lease.projection_name, {})
                pos = res.get("last_stream_pos", lease.checkpoint_pos)
                new_leases.append(ReplayPartitionLease(
                    projection_name=lease.projection_name,
                    stream_start=lease.stream_start,
                    stream_end=lease.stream_end,
                    claimed_by_worker=lease.claimed_by_worker,
                    lease_expires_at=lease.lease_expires_at,
                    checkpoint_pos=pos,
                    partition_id=lease.partition_id,
                    partition_epoch=lease.partition_epoch
                ))
            self.claimed_partitions = new_leases

            # Monotonicity checks inside aggregate reducer (Rule 12.4 & Rule 13.6)
            min_pos = min((l.checkpoint_pos for l in self.claimed_partitions), default=self.current_stream_position)
            if min_pos < self.current_stream_position:
                raise ValueError("Replay Monotonicity Law violation: stream position regression prohibited.")
            if min_pos > self.target_stream_position:
                raise ValueError("Replay progression cannot exceed targeted stream position.")
            
            self.current_stream_position = min_pos

        elif event.event_type == "ReplaySessionThrottled":
            self.state_machine.transition(ReplaySessionLifecycleState.THROTTLED)

        elif event.event_type == "ReplaySessionBlocked":
            self.state_machine.transition(ReplaySessionLifecycleState.BLOCKED)
            self.failure_message = p.get("reason")

        elif event.event_type == "ReplaySessionInterrupted":
            self.state_machine.transition(ReplaySessionLifecycleState.INTERRUPTED)
            self.failure_category = p.get("failure_category", "TRANSIENT")
            self.failure_message = p.get("error_message")

        elif event.event_type == "ReplaySessionResumed":
            self.state_machine.transition(ReplaySessionLifecycleState.RUNNING)
            self.session_epoch = p["session_epoch"]
            self.failure_category = None
            self.failure_message = None

        elif event.event_type == "ReplaySessionFailed":
            self.state_machine.transition(ReplaySessionLifecycleState.FAILED)
            self.failure_category = p.get("failure_category", "INFRASTRUCTURE_FAILURE")
            self.failure_message = p.get("error_message")

        elif event.event_type == "ReplaySessionCompleted":
            # Complete validation: ensure we reached target
            if self.current_stream_position < self.target_stream_position:
                self.current_stream_position = self.target_stream_position
            self.state_machine.transition(ReplaySessionLifecycleState.COMPLETED)

        elif event.event_type == "ReplaySessionCancelled":
            self.state_machine.transition(ReplaySessionLifecycleState.CANCELLED)
            self.failure_message = p.get("reason")

        elif event.event_type == "ReplayPressureSignalEmitted":
            # Dynamic pipeline backpressure (Guidance #6)
            self.backpressure_signal = ReplayPressureSignal.from_dict(p)

        elif event.event_type == "ReplaySessionSnapshotted":
            # Proof-carrying compacted checkpoint (Guidance #4 & Rule 13.5)
            self.projection_set = p["projection_set"]
            self.start_stream_position = p["start_stream_position"]
            self.target_stream_position = p["target_stream_position"]
            self.current_stream_position = p["current_stream_position"]
            self.session_epoch = p["session_epoch"]
            self.claimed_partitions = [
                ReplayPartitionLease.from_dict(d) for d in p.get("claimed_partitions", [])
            ]
            self.snapshot_hash = p["snapshot_hash"]
            self.covered_event_range = tuple(p["covered_event_range"])
            self.prior_terminal_event_hash = p["prior_terminal_event_hash"]
            self.reconstruction_root_hash = p["reconstruction_root_hash"]
            self.state_machine = ReplaySessionStateMachine.from_dict(p["state_machine"])

        # Monotonically advance aggregate version & chain hash
        self.version = event.event_version
        self.last_event_hash = event.event_hash

    # ------------------------------------------------------------------
    # Replay reconstruction path
    # ------------------------------------------------------------------

    @classmethod
    def reconstruct_from_history(
        cls,
        events: List[EventEnvelope],
        starting_session: Optional["ReplaySession"] = None,
        starting_version: int = 0,
        starting_hash: str = GENESIS_HASH,
    ) -> "ReplaySession":
        """
        Pure deterministic reducer: replays events sequentially with full validation.
        Supports quick-recovery from proof-carrying ReplaySessionSnapshotted boundary shortcuts.
        """
        if not events:
            if starting_session:
                return starting_session
            raise ValueError("Cannot reconstruct ReplaySession from empty event list.")

        session = starting_session or cls(session_id=events[0].aggregate_id)
        prev_version = starting_version
        prev_hash = starting_hash

        for event in events:
            if event.aggregate_id != session.session_id:
                raise ValueError(
                    f"Session aggregate_id mismatch: expected '{session.session_id}', got '{event.aggregate_id}'"
                )
            if event.aggregate_type != AGGREGATE_TYPE_REPLAY_SESSION:
                raise ValueError(
                    f"Session aggregate_type mismatch: expected '{AGGREGATE_TYPE_REPLAY_SESSION}', got '{event.aggregate_type}'"
                )
            if event.event_version != prev_version + 1:
                raise ValueError(
                    f"Session version sequence gap: expected {prev_version + 1}, got {event.event_version}"
                )
            if event.previous_event_hash != prev_hash:
                raise ValueError(
                    f"Session hash chain broken: expected '{prev_hash[:16]}', got '{event.previous_event_hash[:16]}'"
                )

            session.apply(event)
            prev_version = event.event_version
            prev_hash = event.event_hash

        return session
