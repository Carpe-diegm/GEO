"""
partition_allocator.py — Phase 30: Partition Allocator & Epoch Fencing

Coordinates stable partition assignments, deterministic rebalancing, and strict
epoch fencing checks with security-level governance violations.

GEO Constitution §13 compliance:
  - Rule 13.2: Epoch fencing checks with security-level rejections.
  - Rule 13.4: Stable partition identity is preserved across rebalances.
"""

import hashlib
import logging
import uuid
from typing import List, Dict, Optional
from datetime import datetime, timezone

from backend.app.core.execution.event_store import EventStore, build_event
from backend.app.core.execution.worker_registry import WorkerMetadata
from backend.app.core.execution.replay_session import ReplayPartitionLease

logger = logging.getLogger(__name__)


class PartitionAllocator:
    """
    Deterministic partition allocator and fencing registry.
    """
    def __init__(self, event_store: EventStore):
        self.event_store = event_store

    def allocate_partitions_deterministic(
        self,
        session_id: str,
        projections: List[str],
        healthy_workers: List[WorkerMetadata],
        lease_timeout_sec: float,
        target_position: int,
        projection_checkpoints: Dict[str, int],
        current_epoch: int
    ) -> List[ReplayPartitionLease]:
        """
        Performs a strictly deterministic partition assignment (Guidance #2).
        Guarantees stable partition mapping using sorted IDs and hashing.
        Stable partition ID is derived by combining session and projection identifiers (Rule 13.4).
        """
        if not healthy_workers:
            logger.warning("No healthy workers available for partition allocation.")
            return []

        # Step 1: Stable sort active workers by ID to guarantee consistent hashing slot
        sorted_workers = sorted(healthy_workers, key=lambda w: w.worker_id)
        num_workers = len(sorted_workers)

        # Step 2: Establish lease times
        now = datetime.now(timezone.utc)
        expires_dt = now + datetime.timedelta(seconds=lease_timeout_sec) if hasattr(datetime, "timedelta") else now
        # Fallback to python standard addition
        from datetime import timedelta
        expires_dt = now + timedelta(seconds=lease_timeout_sec)

        allocated_leases = []
        
        # Step 3: Map projection partitions to worker slots deterministically
        for proj in sorted(projections):
            # Stable partition hashing
            hash_val = int(hashlib.md5(f"{session_id}:{proj}".encode("utf-8")).hexdigest(), 16)
            slot = hash_val % num_workers
            worker = sorted_workers[slot]

            # Reconstruct stable partition identity (Rule 13.4)
            # Partition ID remains constant across epochs/workers
            partition_id = f"part-{session_id}-{proj}"
            start_pos = projection_checkpoints.get(proj, 0)

            lease = ReplayPartitionLease(
                partition_id=partition_id,
                partition_epoch=current_epoch,
                projection_name=proj,
                stream_start=start_pos,
                stream_end=target_position,
                claimed_by_worker=worker.worker_id,
                lease_expires_at=expires_dt.isoformat(),
                checkpoint_pos=start_pos
            )
            allocated_leases.append(lease)

        return allocated_leases

    def verify_epoch_fencing(
        self,
        session_id: str,
        partition_id: str,
        worker_id: str,
        attempted_epoch: int,
        expected_epoch: int,
        attempted_position: int
    ) -> bool:
        """
        Validates epoch fencing values. If validation fails, emits a high-priority,
        security-level governance rejection event (Guidance #3 & Rule 13.2).
        """
        if attempted_epoch != expected_epoch:
            logger.critical(
                f"EPOCH FENCING VIOLATION: Stale worker '{worker_id}' attempted check-in on partition '{partition_id}' "
                f"with epoch {attempted_epoch}, but current active epoch is {expected_epoch}!"
            )
            
            # Emit security-level ReplayLeaseFenceViolation system event
            self._emit_governance_rejection(
                event_type="ReplayLeaseFenceViolation",
                session_id=session_id,
                payload={
                    "partition_id": partition_id,
                    "worker_id": worker_id,
                    "attempted_epoch": attempted_epoch,
                    "expected_epoch": expected_epoch,
                    "attempted_position": attempted_position,
                    "severity": "CRITICAL_GOVERNANCE",
                    "reason": "Fence violation by stale partition writer."
                }
            )
            return False
        return True

    def _emit_governance_rejection(self, event_type: str, session_id: str, payload: dict) -> None:
        """
        Saves a specialized GOVERNANCE-level event to the ledger (Guidance #3).
        """
        latest_ver = self.event_store.get_latest_version(session_id)
        latest_hash = self.event_store.get_latest_event_hash(session_id)

        event = build_event(
            event_type=event_type,
            event_category="GOVERNANCE",  # High-priority security category
            aggregate_type="REPLAY_SESSION",
            aggregate_id=session_id,
            event_version=latest_ver + 1,
            payload=payload,
            previous_event_hash=latest_hash,
            correlation_id=str(uuid.uuid4()),
            causation_id=str(uuid.uuid4()),
            schema_version="v1"
        )
        self.event_store.save_events(session_id, [event])
