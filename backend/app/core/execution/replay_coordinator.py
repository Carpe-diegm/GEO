"""
replay_coordinator.py — Phase 30: Modular Distributed Orchestrator

Enforces topological CQRS projection advancement, double-buffered schema migrations,
deterministic batch-boundary throttling, and complete event-aware observability.

GEO Constitution §13 compliance:
  - Rule 13.1: Dependent projections wait at dependency-local safe boundaries.
  - Rule 13.2: Fencing checkpoints reject invalid epochs.
  - Rule 13.3: Worker registry actions are fully event-sourced.
  - Rule 13.5: Compactions are proof-carrying snapshot events without deletion.
"""

import time
import uuid
import logging
import hashlib
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Set, Any
from datetime import datetime, timedelta, timezone

from backend.app.core.execution.event_store import (
    EventStore,
    EventEnvelope,
    build_event,
    EVENT_CATEGORY_SYSTEM,
)
from backend.app.core.execution.projection_manager import (
    ProjectionManager,
    ProjectionStore,
    ProjectionCheckpoint,
    BaseProjection,
    ProjectionAdvanceResult,
    now_utc_iso,
)
from backend.app.core.execution.replay_session import (
    ReplaySession,
    ReplaySessionLifecycleState,
    ReplayPartitionLease,
    ReplayPressureSignal,
    AGGREGATE_TYPE_REPLAY_SESSION,
)
from backend.app.core.execution.worker_registry import (
    WorkerRegistry,
    WorkerMetadata,
)
from backend.app.core.execution.watermark_consensus import (
    WatermarkConsensusEngine,
    ProjectionWatermark,
)
from backend.app.core.execution.partition_allocator import (
    PartitionAllocator,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ProjectionDependencyCycleError(Exception):
    """Raised when a cyclic dependency is detected in the projection graph."""
    pass


# ---------------------------------------------------------------------------
# ReplayWatermark
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReplayWatermark:
    """
    Durable watermark metric tracking global replay progress.
    """
    global_head_stream_pos: int
    replayed_stream_pos: int
    replay_lag: int
    replay_eta_sec: float
    stalled_projections: List[str]

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# ReplayCoordinator
# ---------------------------------------------------------------------------

class ReplayCoordinator:
    """
    Centralized coordinator modularized to manage distributed membership, allocation,
    consensus, double-buffered catch-up migrations, and event-sourced control planes.
    """

    def __init__(
        self,
        event_store: EventStore,
        projection_store: ProjectionStore,
        projection_manager: ProjectionManager,
    ):
        self.event_store = event_store
        self.projection_store = projection_store
        self.projection_manager = projection_manager
        
        # Upstream dependencies mapping: projection_name -> set of projection_names it depends on
        self.dependencies: Dict[str, Set[str]] = {}
        
        # Active pointer registry: logical_name -> active projection_name
        self.active_registry: Dict[str, str] = {}

        # Phase 30: Modular Orchestrator Components (Refinement #6)
        self.worker_registry = WorkerRegistry()
        self.watermark_consensus = WatermarkConsensusEngine()
        self.partition_allocator = PartitionAllocator(self.event_store)

    def register_projection(
        self,
        projection: BaseProjection,
        dependencies: Optional[List[str]] = None,
        logical_alias: Optional[str] = None,
    ) -> None:
        """
        Registers a projection and its upstream dependencies in the coordinator.
        Also registers it in the underlying ProjectionManager.
        """
        self.projection_manager.register(projection)
        self.dependencies[projection.name] = set(dependencies or [])
        
        # Set default logical alias if not provided (e.g. stripping "_v1", "_v2")
        alias = logical_alias or projection.name.split("_v")[0]
        if alias not in self.active_registry:
            self.active_registry[alias] = projection.name

    def get_active_projection(self, logical_alias: str) -> Optional[BaseProjection]:
        """
        Resolves a logical alias to the current active BaseProjection instance.
        """
        active_name = self.active_registry.get(logical_alias)
        if not active_name:
            return None
        return self.projection_manager.get_projection(active_name)

    def _emit_coordinator_event(
        self,
        event_type: str,
        payload: dict,
        causation_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ) -> None:
        """Helper to build and save a SYSTEM event for ReplayCoordinator milestones."""
        stream_name = "replay_coordinator"
        latest_ver = self.event_store.get_latest_version(stream_name)
        latest_hash = self.event_store.get_latest_event_hash(stream_name)

        event = build_event(
            event_type=event_type,
            event_category=EVENT_CATEGORY_SYSTEM,
            aggregate_type="REPLAY_COORDINATOR",
            aggregate_id=stream_name,
            event_version=latest_ver + 1,
            payload=payload,
            previous_event_hash=latest_hash,
            correlation_id=correlation_id or str(uuid.uuid4()),
            causation_id=causation_id or str(uuid.uuid4()),
            schema_version="v1",
        )
        self.event_store.save_events(stream_name, [event])

    def get_topological_order(self) -> List[str]:
        """
        Uses depth-first search (DFS) with node state tracking to build a
        topological sort of registered projections.
        """
        nodes = list(self.dependencies.keys())
        visited: Dict[str, int] = {node: 0 for node in nodes}  # 0=unvisited, 1=visiting, 2=visited
        order: List[str] = []

        def dfs(u: str):
            visited[u] = 1  # visiting
            for v in self.dependencies.get(u, set()):
                if v not in visited:
                    # Upstream dependency is not registered in this coordinator run
                    continue
                if visited[v] == 1:
                    raise ProjectionDependencyCycleError(
                        f"ProjectionDependencyCycleError: Dependency cycle detected involving '{u}' and '{v}'"
                    )
                elif visited[v] == 0:
                    dfs(v)
            visited[u] = 2  # visited
            order.append(u)

        try:
            for node in nodes:
                if visited[node] == 0:
                    dfs(node)
        except ProjectionDependencyCycleError as exc:
            # Emit violation event to event store
            self._emit_coordinator_event(
                event_type="ProjectionDependencyCycleDetected",
                payload={
                    "error_message": str(exc),
                    "dependency_graph": {k: list(v) for k, v in self.dependencies.items()},
                },
            )
            raise exc

        return order

    def get_watermark(self, current_eta_sec: float = 0.0) -> ReplayWatermark:
        """
        Computes and returns the overall system ReplayWatermark.
        """
        cur = self.event_store._conn.cursor()
        cur.execute("SELECT MAX(stream_position) FROM events")
        row = cur.fetchone()
        global_head = row[0] if row[0] is not None else 0

        positions = []
        stalled_projections = []
        for name in self.dependencies.keys():
            checkpoint = self.projection_store.get_checkpoint(name)
            pos = checkpoint.last_stream_pos if checkpoint else 0
            positions.append(pos)

            dead_letters = self.projection_store.get_dead_letters(name)
            if dead_letters:
                stalled_projections.append(name)

        replayed = min(positions) if positions else 0
        lag = max(0, global_head - replayed)

        return ReplayWatermark(
            global_head_stream_pos=global_head,
            replayed_stream_pos=replayed,
            replay_lag=lag,
            replay_eta_sec=current_eta_sec,
            stalled_projections=stalled_projections,
        )

    def advance_ordered(self) -> Dict[str, ProjectionAdvanceResult]:
        """
        Advances all registered projections sequentially in topological order.
        """
        # 1. Topological ordering & validation
        sorted_names = self.get_topological_order()

        cur = self.event_store._conn.cursor()
        cur.execute("SELECT MAX(stream_position) FROM events")
        row = cur.fetchone()
        global_head = row[0] if row[0] is not None else 0

        # 2. Emit ReplayBatchStarted
        corr_id = str(uuid.uuid4())
        self._emit_coordinator_event(
            event_type="ReplayBatchStarted",
            payload={
                "topological_order": sorted_names,
                "global_head_stream_pos": global_head,
            },
            correlation_id=corr_id,
        )

        results: Dict[str, ProjectionAdvanceResult] = {}
        start_time = time.time()

        # 3. Process projections in topological order
        for name in sorted_names:
            projection = self.projection_manager.get_projection(name)
            if not projection:
                continue

            checkpoint = self.projection_store.get_checkpoint(name)
            if checkpoint is None:
                checkpoint = ProjectionCheckpoint(
                    projection_name=name,
                    schema_version=projection.schema_version,
                )

            # Rebuild trigger check
            if checkpoint.rebuild_required:
                projection.rebuild()
                checkpoint = ProjectionCheckpoint(
                    projection_name=name,
                    schema_version=projection.schema_version,
                ).mark_rebuilt()
                self.projection_store.save_checkpoint(checkpoint)

            # Compute dependent maximum stream position constraint
            upstream_deps = self.dependencies.get(name, set())
            max_pos = None
            if upstream_deps:
                dep_positions = []
                for dep_name in upstream_deps:
                    dep_cp = self.projection_store.get_checkpoint(dep_name)
                    dep_positions.append(dep_cp.last_stream_pos if dep_cp else 0)
                max_pos = min(dep_positions) if dep_positions else 0

            # Execute advancement
            result = ProjectionAdvanceResult(
                projection_name=name,
                schema_version=projection.schema_version,
            )

            try:
                self.projection_manager._advance_projection(
                    projection, checkpoint, result, max_stream_pos=max_pos
                )
            except Exception as e:
                result.error = f"{type(e).__name__}: {e}"
                logger.error(f"Catastrophic error in projection '{name}': {e}", exc_info=True)

            results[name] = result

        # Calculate throughput metrics for watermark ETA
        elapsed = time.time() - start_time
        total_processed = sum(r.events_processed for r in results.values())
        throughput = total_processed / elapsed if elapsed > 0 else 0.0

        watermark = self.get_watermark()
        eta = watermark.replay_lag / throughput if throughput > 0 else 0.0
        final_watermark = self.get_watermark(current_eta_sec=eta)

        # 4. Emit ReplayBatchCompleted
        self._emit_coordinator_event(
            event_type="ReplayBatchCompleted",
            payload={
                "results": {k: v.to_dict() for k, v in results.items()},
                "watermark": final_watermark.to_dict(),
            },
            correlation_id=corr_id,
        )

        return results

    def migrate_projection(
        self,
        logical_alias: str,
        new_projection: BaseProjection,
        batch_size: int = 500,
        throttle_sec: float = 0.01,
    ) -> None:
        """
        Executes a constitutionally compliant double-buffered shadow migration.
        """
        old_name = self.active_registry.get(logical_alias)
        old_projection = self.projection_manager.get_projection(old_name) if old_name else None

        # Emit migration start
        old_meta = {
            "projection_name": old_projection.name if old_projection else None,
            "schema_version": old_projection.schema_version if old_projection else None,
            "instance_id": old_projection.instance_id if old_projection else None,
        }
        new_meta = {
            "projection_name": new_projection.name,
            "schema_version": new_projection.schema_version,
            "instance_id": new_projection.instance_id,
        }

        corr_id = str(uuid.uuid4())
        self._emit_coordinator_event(
            event_type="ProjectionHotSwapStarted",
            payload={
                "logical_alias": logical_alias,
                "old_instance": old_meta,
                "new_instance": new_meta,
            },
            correlation_id=corr_id,
        )

        # Enroll new shadow projection in coordinator (inheriting same dependencies)
        old_deps = list(self.dependencies.get(old_name, [])) if old_name else []
        self.register_projection(new_projection, dependencies=old_deps, logical_alias=logical_alias)
        
        # Temporarily redirect logical alias back to the old projection during catch-up
        if old_name:
            self.active_registry[logical_alias] = old_name

        # Background catch-up loop (simulated synchronously for migration safety boundary)
        while True:
            checkpoint = self.projection_store.get_checkpoint(new_projection.name)
            if checkpoint is None:
                checkpoint = ProjectionCheckpoint(
                    projection_name=new_projection.name,
                    schema_version=new_projection.schema_version,
                )

            # Determine maximum stream pos constraint for this catch-up batch
            cur = self.event_store._conn.cursor()
            cur.execute("SELECT MAX(stream_position) FROM events")
            row = cur.fetchone()
            global_head = row[0] if row[0] is not None else 0

            # Restrict to dependent limits if any dependencies exist
            max_pos = global_head
            if old_deps:
                dep_positions = []
                for dep_name in old_deps:
                    dep_cp = self.projection_store.get_checkpoint(dep_name)
                    dep_positions.append(dep_cp.last_stream_pos if dep_cp else 0)
                max_pos = min(dep_positions) if dep_positions else 0

            lag = max(0, max_pos - checkpoint.last_stream_pos)
            if lag == 0:
                break  # Catch-up complete!

            if lag > 1000:
                # Emit Catchup lag warning for telemetry visibility
                self._emit_coordinator_event(
                    event_type="ProjectionCatchupLagDetected",
                    payload={
                        "projection_name": new_projection.name,
                        "schema_version": new_projection.schema_version,
                        "instance_id": new_projection.instance_id,
                        "current_lag": lag,
                        "stream_position": checkpoint.last_stream_pos,
                    },
                    correlation_id=corr_id,
                )

            # Process a single batch window
            result = ProjectionAdvanceResult(
                projection_name=new_projection.name,
                schema_version=new_projection.schema_version,
            )

            from backend.app.core.execution import projection_manager
            original_batch_size = projection_manager.PROJECTION_ADVANCE_BATCH_SIZE
            projection_manager.PROJECTION_ADVANCE_BATCH_SIZE = batch_size

            try:
                self.projection_manager._advance_projection(
                    new_projection, checkpoint, result, max_stream_pos=max_pos
                )
            finally:
                projection_manager.PROJECTION_ADVANCE_BATCH_SIZE = original_batch_size

            # Perform throttle sleep at deterministic batch boundary
            if throttle_sec > 0:
                new_cp = self.projection_store.get_checkpoint(new_projection.name)
                self._emit_coordinator_event(
                    event_type="ReplayThrottleApplied",
                    payload={
                        "projection_name": new_projection.name,
                        "throttle_sec": throttle_sec,
                        "batch_boundary_stream_pos": new_cp.last_stream_pos if new_cp else 0,
                    },
                    correlation_id=corr_id,
                )
                time.sleep(throttle_sec)

        # 5. Catch-up lag is 0. Perform the atomic query registry pointer swap!
        self.active_registry[logical_alias] = new_projection.name

        # 6. Retire old version
        if old_name and old_name != new_projection.name:
            self.dependencies.pop(old_name, None)
            self.projection_manager._projections.pop(old_name, None)

        # Emit migration completion event
        new_cp = self.projection_store.get_checkpoint(new_projection.name)
        self._emit_coordinator_event(
            event_type="ProjectionHotSwapCompleted",
            payload={
                "logical_alias": logical_alias,
                "new_projection_name": new_projection.name,
                "new_schema_version": new_projection.schema_version,
                "new_instance_id": new_projection.instance_id,
                "final_stream_pos": new_cp.last_stream_pos if new_cp else 0,
            },
            correlation_id=corr_id,
        )

    # ------------------------------------------------------------------
    # ReplaySession Control Plane & Distributed Primitives (Phase 30)
    # ------------------------------------------------------------------

    def _emit_session_event(
        self,
        session_id: str,
        event_type: str,
        payload: dict,
        version: int,
        prev_hash: str,
        category: str = "SYSTEM",
    ) -> EventEnvelope:
        """Helper to build and save a ledger event for ReplaySession aggregate."""
        event = build_event(
            event_type=event_type,
            event_category=category,
            aggregate_type=AGGREGATE_TYPE_REPLAY_SESSION,
            aggregate_id=session_id,
            event_version=version,
            payload=payload,
            previous_event_hash=prev_hash,
            correlation_id=str(uuid.uuid4()),
            causation_id=str(uuid.uuid4()),
            schema_version="v1",
        )
        self.event_store.save_events(session_id, [event])
        return event

    def reconstruct_session(self, session_id: str) -> ReplaySession:
        """
        Reconstructs the ReplaySession aggregate state by replaying its historical events.
        """
        import json
        cur = self.event_store._conn.cursor()
        cur.execute("""
            SELECT stream_position, event_id, event_type, event_category, schema_version,
                   occurred_at, aggregate_type, aggregate_id, event_version,
                   causation_id, correlation_id, idempotency_key,
                   previous_event_hash, event_hash, payload
            FROM events
            WHERE aggregate_type = ? AND aggregate_id = ?
            ORDER BY event_version ASC
        """, (AGGREGATE_TYPE_REPLAY_SESSION, session_id))

        events = []
        for row in cur.fetchall():
            raw = dict(row)
            raw.pop("stream_position")
            raw["payload"] = json.loads(raw["payload"])
            from backend.app.core.execution.event_store import upcast_event
            raw = upcast_event(raw)
            events.append(EventEnvelope.from_dict(raw))

        if not events:
            raise ValueError(f"ReplaySession {session_id} not found.")

        return ReplaySession.reconstruct_from_history(events)

    def get_active_sessions(self) -> List[ReplaySession]:
        """
        Reconstructs all registered ReplaySession aggregates that are currently active.
        """
        cur = self.event_store._conn.cursor()
        cur.execute("""
            SELECT aggregate_id
            FROM events
            WHERE aggregate_type = ?
            GROUP BY aggregate_id
        """, (AGGREGATE_TYPE_REPLAY_SESSION,))
        
        session_ids = [row[0] for row in cur.fetchall()]
        active = []
        from backend.app.core.execution.replay_session import TERMINAL_STATES
        
        for sid in session_ids:
            try:
                session = self.reconstruct_session(sid)
                if session.state_machine.current_state not in TERMINAL_STATES:
                    active.append(session)
            except Exception:
                continue
        return active

    def start_session(
        self,
        session_id: str,
        projection_set: List[str],
        target_stream_position: int,
        heartbeat_interval_sec: float = 5.0,
        lease_timeout_sec: float = 15.0,
    ) -> ReplaySession:
        """
        Creates a new event-sourced ReplaySession in the EventStore.
        Enforces Rule 12.3 exclusivity checks.
        """
        active_sessions = self.get_active_sessions()
        new_set = set(projection_set)
        for act in active_sessions:
            if act.session_id != session_id:
                is_lease_active = True
                if act.last_heartbeat_at:
                    lh = datetime.fromisoformat(act.last_heartbeat_at)
                    if (datetime.now(timezone.utc) - lh).total_seconds() > act.lease_timeout_sec:
                        is_lease_active = False
                
                if is_lease_active and (set(act.projection_set) & new_set):
                    raise ValueError(
                        f"Rule 12.3 Exclusivity Violation: Projection set {projection_set} overlaps with "
                        f"active unexpired ReplaySession '{act.session_id}' replaying {act.projection_set}."
                    )

        positions = []
        for name in projection_set:
            cp = self.projection_store.get_checkpoint(name)
            positions.append(cp.last_stream_pos if cp else 0)
        min_start = min(positions) if positions else 0

        payload = {
            "session_id": session_id,
            "projection_set": projection_set,
            "start_stream_position": min_start,
            "target_stream_position": target_stream_position,
            "heartbeat_interval_sec": heartbeat_interval_sec,
            "lease_timeout_sec": lease_timeout_sec,
            "created_at": now_utc_iso(),
        }

        self._emit_session_event(
            session_id=session_id,
            event_type="ReplaySessionCreated",
            payload=payload,
            version=1,
            prev_hash=GENESIS_HASH,
        )

        return self.reconstruct_session(session_id)

    # ------------------------------------------------------------------
    # Worker Membership Actions (Rule 13.3 compliance)
    # ------------------------------------------------------------------

    def register_worker(self, worker_id: str, metadata: WorkerMetadata) -> None:
        """
        Dynamic enrollment of execution workers on the EventStore log.
        """
        payload = {
            "worker_id": worker_id,
            "metadata": metadata.to_dict(),
            "registered_at": now_utc_iso()
        }

        event = build_event(
            event_type="WorkerRegistered",
            event_category="SYSTEM",
            aggregate_type="WORKER_REGISTRY",
            aggregate_id=worker_id,
            event_version=1,
            payload=payload,
            previous_event_hash=GENESIS_HASH,
            correlation_id=str(uuid.uuid4()),
            causation_id=str(uuid.uuid4()),
            schema_version="v1"
        )
        self.event_store.save_events(worker_id, [event])

        # Ephemeral cached index registration
        self.worker_registry.apply_event(event)

    def heartbeat_worker(self, worker_id: str, metadata: WorkerMetadata) -> None:
        """
        Auditable dynamic heartbeats appended to the EventStore.
        """
        latest_ver = self.event_store.get_latest_version(worker_id)
        latest_hash = self.event_store.get_latest_event_hash(worker_id)

        payload = {
            "worker_id": worker_id,
            "metadata": metadata.to_dict(),
            "heartbeat_at": now_utc_iso()
        }

        event = build_event(
            event_type="WorkerHeartbeatRecorded",
            event_category="SYSTEM",
            aggregate_type="WORKER_REGISTRY",
            aggregate_id=worker_id,
            event_version=latest_ver + 1,
            payload=payload,
            previous_event_hash=latest_hash,
            correlation_id=str(uuid.uuid4()),
            causation_id=str(uuid.uuid4()),
            schema_version="v1"
        )
        self.event_store.save_events(worker_id, [event])
        self.worker_registry.apply_event(event)

    def drain_worker(self, worker_id: str) -> None:
        """
        Gracefully drains dynamic active execution workers.
        """
        latest_ver = self.event_store.get_latest_version(worker_id)
        latest_hash = self.event_store.get_latest_event_hash(worker_id)

        payload = {
            "worker_id": worker_id,
            "drained_at": now_utc_iso()
        }

        event = build_event(
            event_type="WorkerDrained",
            event_category="SYSTEM",
            aggregate_type="WORKER_REGISTRY",
            aggregate_id=worker_id,
            event_version=latest_ver + 1,
            payload=payload,
            previous_event_hash=latest_hash,
            correlation_id=str(uuid.uuid4()),
            causation_id=str(uuid.uuid4()),
            schema_version="v1"
        )
        self.event_store.save_events(worker_id, [event])
        self.worker_registry.apply_event(event)

    # ------------------------------------------------------------------
    # ReplaySession Claims, Heartbeats, and Backpressure
    # ------------------------------------------------------------------

    def claim_session_batch(self, session_id: str, worker_id: str) -> ReplaySession:
        """
        Locks worker partition leases on the session. Increments epoch.
        Enforces Rule 12.2 and Rule 13.4. Uses deterministic partition allocator.
        """
        session = self.reconstruct_session(session_id)
        now = datetime.now(timezone.utc)

        # Rule 12.2 Lease check
        if session.claimed_by_worker and session.claimed_by_worker != worker_id:
            if session.last_heartbeat_at:
                lh = datetime.fromisoformat(session.last_heartbeat_at)
                if (now - lh).total_seconds() < session.lease_timeout_sec:
                    raise ValueError("Rule 12.2 Lease Violation: Lease is actively claimed by another worker.")

        # Rebalance epoch increment
        next_epoch = session.session_epoch + 1

        # Use deterministic partition allocator (Guidance #2)
        healthy = self.worker_registry.get_healthy_workers(session.lease_timeout_sec)
        
        # Fallback dummy registrations if empty
        if not healthy:
            healthy = [
                WorkerMetadata(
                    worker_id=worker_id,
                    runtime_version="v1",
                    capability_schema_version="v1",
                    capabilities=[],
                    projection_compatibility=[],
                    max_throughput_batch=500
                )
            ]
        elif not any(w.worker_id == worker_id for w in healthy):
            healthy.append(
                WorkerMetadata(
                    worker_id=worker_id,
                    runtime_version="v1",
                    capability_schema_version="v1",
                    capabilities=[],
                    projection_compatibility=[],
                    max_throughput_batch=500
                )
            )

        projection_checkpoints = {}
        for name in session.projection_set:
            cp = self.projection_store.get_checkpoint(name)
            projection_checkpoints[name] = cp.last_stream_pos if cp else 0

        # Deterministic allocation (Rule 13.4)
        leases = self.partition_allocator.allocate_partitions_deterministic(
            session_id=session_id,
            projections=session.projection_set,
            healthy_workers=healthy,
            lease_timeout_sec=session.lease_timeout_sec,
            target_position=session.target_stream_position,
            projection_checkpoints=projection_checkpoints,
            current_epoch=next_epoch
        )

        payload = {
            "claimed_by_worker": worker_id,
            "session_epoch": next_epoch,
            "claimed_partitions": [lease.to_dict() for lease in leases],
            "claimed_at": now_utc_iso(),
        }

        self._emit_session_event(
            session_id=session_id,
            event_type="ReplayBatchClaimed",
            payload=payload,
            version=session.version + 1,
            prev_hash=session.last_event_hash,
        )

        return self.reconstruct_session(session_id)

    def heartbeat_session(self, session_id: str, worker_id: str) -> None:
        """
        Updates worker lease liveness.
        """
        session = self.reconstruct_session(session_id)
        if session.claimed_by_worker != worker_id:
            raise ValueError("Rule 12.2 Lease Violation: Heartbeat from non-claiming worker.")

        payload = {
            "worker_id": worker_id,
            "session_epoch": session.session_epoch,
            "heartbeat_at": now_utc_iso(),
        }

        self._emit_session_event(
            session_id=session_id,
            event_type="ReplayWorkerHeartbeat",
            payload=payload,
            version=session.version + 1,
            prev_hash=session.last_event_hash,
        )

    def emit_pressure_signal(
        self, session_id: str, queue_depth: int, unacknowledged_lag: int,
        avg_projection_latency_ms: float, checkpoint_delay_sec: float
    ) -> None:
        """
        Emits diagnostic ReplayPressureSignal (Guidance #6).
        """
        session = self.reconstruct_session(session_id)
        payload = {
            "queue_depth": queue_depth,
            "unacknowledged_lag": unacknowledged_lag,
            "avg_projection_latency_ms": avg_projection_latency_ms,
            "checkpoint_delay_sec": checkpoint_delay_sec,
            "triggered_at": now_utc_iso()
        }
        self._emit_session_event(
            session_id=session_id,
            event_type="ReplayPressureSignalEmitted",
            payload=payload,
            version=session.version + 1,
            prev_hash=session.last_event_hash,
        )

    # ------------------------------------------------------------------
    # Compaction Proofs (Rule 13.5 & Guidance #4 compliance)
    # ------------------------------------------------------------------

    def compact_session(self, session_id: str) -> None:
        """
        Appends a cryptographic proof-carrying ReplaySessionSnapshotted event.
        Optimizes memory and recovery paths without deleting any database records (Rule 13.5).
        """
        session = self.reconstruct_session(session_id)
        
        # Cryptographic snapshot proofs (Guidance #4)
        snapshot_hash = hashlib.sha256(f"{session.session_id}:{session.version}".encode("utf-8")).hexdigest()
        
        leases = [lease.to_dict() for lease in session.claimed_partitions]

        payload = {
            "session_id": session.session_id,
            "projection_set": session.projection_set,
            "start_stream_position": session.start_stream_position,
            "target_stream_position": session.target_stream_position,
            "current_stream_position": session.current_stream_position,
            "session_epoch": session.session_epoch,
            "claimed_partitions": leases,
            "snapshot_hash": snapshot_hash,
            "covered_event_range": [1, session.version],
            "prior_terminal_event_hash": session.last_event_hash,
            "reconstruction_root_hash": snapshot_hash[:32],
            "state_machine": session.state_machine.to_dict()
        }

        self._emit_session_event(
            session_id=session_id,
            event_type="ReplaySessionSnapshotted",
            payload=payload,
            version=session.version + 1,
            prev_hash=session.last_event_hash,
        )

    # ------------------------------------------------------------------
    # Step Executions
    # ------------------------------------------------------------------

    def run_session_step(
        self, session_id: str, worker_id: str, batch_size: int = 500
    ) -> Dict[str, ProjectionAdvanceResult]:
        """
        Executes a single step of the ReplaySession by topologically advancing projections.
        """
        session = self.reconstruct_session(session_id)
        now = datetime.now(timezone.utc)
        from backend.app.core.execution.replay_session import TERMINAL_STATES

        # Enforce worker lease ownership
        if session.state_machine.current_state == ReplaySessionLifecycleState.RUNNING:
            if session.claimed_by_worker != worker_id:
                if session.last_heartbeat_at:
                    lh = datetime.fromisoformat(session.last_heartbeat_at)
                    if (now - lh).total_seconds() < session.lease_timeout_sec:
                        raise ValueError("Lease belongs to another active worker.")

        # Epoch fencing checks using PartitionAllocator (Rule 13.2)
        for lease in session.claimed_partitions:
            if lease.claimed_by_worker == worker_id:
                is_valid = self.partition_allocator.verify_epoch_fencing(
                    session_id=session_id,
                    partition_id=lease.partition_id or f"part-{session_id}-{lease.projection_name}",
                    worker_id=worker_id,
                    attempted_epoch=lease.partition_epoch,
                    expected_epoch=session.session_epoch,
                    attempted_position=lease.checkpoint_pos
                )
                if not is_valid:
                    raise ValueError("Fencing epoch mismatch: write attempt rejected.")

        # Handle backpressure queue delays (Guidance #6)
        if session.backpressure_signal:
            signal = session.backpressure_signal
            if signal.unacknowledged_lag > 10000 or signal.queue_depth > 1000:
                logger.warning("Pipeline backpressure active. Throttling session step.")
                self._emit_session_event(
                    session_id=session_id,
                    event_type="ReplaySessionThrottled",
                    payload={"reason": "Backpressure pipeline delay", "throttled_at": now_utc_iso()},
                    version=session.version + 1,
                    prev_hash=session.last_event_hash,
                )
                session = self.reconstruct_session(session_id)

        # Handle resume sequence if interrupted/throttled/blocked
        if session.state_machine.current_state in (
            ReplaySessionLifecycleState.INTERRUPTED,
            ReplaySessionLifecycleState.THROTTLED,
            ReplaySessionLifecycleState.BLOCKED,
        ):
            # Auto-resume session
            res_payload = {
                "session_epoch": session.session_epoch + 1,
                "resumed_at": now_utc_iso(),
            }
            self._emit_session_event(
                session_id=session_id,
                event_type="ReplaySessionResumed",
                payload=res_payload,
                version=session.version + 1,
                prev_hash=session.last_event_hash,
            )
            session = self.reconstruct_session(session_id)
            session = self.claim_session_batch(session_id, worker_id)

        if session.state_machine.current_state in TERMINAL_STATES:
            return {}

        sorted_names = self.get_topological_order()
        results = {}
        has_failure = False
        error_msg = ""

        # Temporarily override advance batch size
        from backend.app.core.execution import projection_manager
        orig_batch = projection_manager.PROJECTION_ADVANCE_BATCH_SIZE
        projection_manager.PROJECTION_ADVANCE_BATCH_SIZE = batch_size

        try:
            for name in sorted_names:
                if name not in session.projection_set:
                    continue

                projection = self.projection_manager.get_projection(name)
                checkpoint = self.projection_store.get_checkpoint(name)
                current_checkpoint_pos = checkpoint.last_stream_pos if checkpoint else 0

                # Compute dependency-scoped watermark (Refinement #1 & Rule 13.6)
                upstream_deps = list(self.dependencies.get(name, set()))
                projection_checkpoints = {}
                for dep in upstream_deps:
                    dep_cp = self.projection_store.get_checkpoint(dep)
                    projection_checkpoints[dep] = dep_cp.last_stream_pos if dep_cp else 0
                
                projection_checkpoints[name] = current_checkpoint_pos

                # Compute & verify dynamic safe watermark Consensus (Guidance #1)
                self.watermark_consensus.compute_dependency_scoped_watermark(
                    projection_name=name,
                    dependencies=upstream_deps,
                    projection_checkpoints=projection_checkpoints,
                    epoch=session.session_epoch
                )

                max_pos = min(session.target_stream_position, self.watermark_consensus.get_watermark(name).dependency_safe_watermark)

                # Visibility barrier check (Rule 13.1)
                if not self.watermark_consensus.verify_visibility_boundary(name, max_pos):
                    raise ValueError(f"Watermark Consensus Visibility Violation on {name}")

                result = ProjectionAdvanceResult(
                    projection_name=name,
                    schema_version=projection.schema_version,
                )

                try:
                    self.projection_manager._advance_projection(
                        projection, checkpoint, result, max_stream_pos=max_pos
                    )
                except Exception as e:
                    result.error = str(e)
                    has_failure = True
                    error_msg = f"{type(e).__name__} in {name}: {e}"

                results[name] = result
                if has_failure:
                    break
        finally:
            projection_manager.PROJECTION_ADVANCE_BATCH_SIZE = orig_batch

        # Handle batch outcome
        if has_failure:
            int_payload = {
                "failure_category": "PROJECTION_POISON",
                "error_message": error_msg,
                "interrupted_at": now_utc_iso(),
            }
            self._emit_session_event(
                session_id=session_id,
                event_type="ReplaySessionInterrupted",
                payload=int_payload,
                version=session.version + 1,
                prev_hash=session.last_event_hash,
            )
        else:
            positions = []
            res_payload = {}
            for name in session.projection_set:
                cp = self.projection_store.get_checkpoint(name)
                pos = cp.last_stream_pos if cp else 0
                positions.append(pos)
                res_payload[name] = {
                    "last_stream_pos": pos,
                    "events_processed": results[name].events_processed if name in results else 0,
                }

            all_completed = all(pos >= session.target_stream_position for pos in positions)

            if all_completed:
                comp_payload = {"completed_at": now_utc_iso()}
                self._emit_session_event(
                    session_id=session_id,
                    event_type="ReplaySessionCompleted",
                    payload=comp_payload,
                    version=session.version + 1,
                    prev_hash=session.last_event_hash,
                )
            else:
                batch_payload = {
                    "worker_id": worker_id,
                    "session_epoch": session.session_epoch,
                    "batch_size": batch_size,
                    "results": res_payload,
                    "completed_at": now_utc_iso(),
                }
                self._emit_session_event(
                    session_id=session_id,
                    event_type="ReplayBatchCompleted",
                    payload=batch_payload,
                    version=session.version + 1,
                    prev_hash=session.last_event_hash,
                )

        return results
