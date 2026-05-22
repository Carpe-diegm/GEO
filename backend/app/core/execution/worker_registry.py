"""
worker_registry.py — Phase 30: Distributed Worker Registry

Enforces event-sourced worker membership records while providing an operational
fast-path ephemeral liveness cache.

GEO Constitution §13 compliance:
  - Rule 13.3: Worker registrations and capacity are fully event-sourced in the ledger.
"""

import logging
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional
from datetime import datetime, timezone

from backend.app.core.execution.event_store import EventEnvelope, build_event

logger = logging.getLogger(__name__)

AGGREGATE_TYPE_WORKER_REGISTRY = "WORKER_REGISTRY"


@dataclass(frozen=True)
class WorkerMetadata:
    """
    Tracks complete worker metadata, version constraints, and target capability metrics.
    """
    worker_id: str
    runtime_version: str
    capability_schema_version: str
    capabilities: List[str]
    projection_compatibility: List[str]
    max_throughput_batch: int

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "WorkerMetadata":
        return cls(**d)


class EphemeralWorkerLiveness:
    """
    In-memory / fast-path read model index representing operational worker liveness and leases.
    """
    def __init__(self, metadata: WorkerMetadata, last_seen_at: datetime):
        self.metadata = metadata
        self.last_seen_at = last_seen_at
        self.is_drained = False


class WorkerRegistry:
    """
    Event-sourced authority for worker dynamic memberships.
    Maintains an ephemeral liveness cache to facilitate high-frequency scheduler queries.
    """
    def __init__(self):
        # Ephemeral read-model index
        self._active_workers: Dict[str, EphemeralWorkerLiveness] = {}

    def is_worker_active(self, worker_id: str, threshold_sec: float = 15.0) -> bool:
        """
        Determines worker liveness via fast-path ephemeral liveness cache.
        """
        live = self._active_workers.get(worker_id)
        if not live or live.is_drained:
            return False
        elapsed = (datetime.now(timezone.utc) - live.last_seen_at).total_seconds()
        return elapsed < threshold_sec

    def get_healthy_workers(self, threshold_sec: float = 15.0) -> List[WorkerMetadata]:
        """
        Returns a list of healthy workers currently indexed in the liveness cache.
        """
        now = datetime.now(timezone.utc)
        healthy = []
        for w_id, live in list(self._active_workers.items()):
            if live.is_drained:
                continue
            elapsed = (now - live.last_seen_at).total_seconds()
            if elapsed < threshold_sec:
                healthy.append(live.metadata)
            else:
                logger.warning(f"Worker '{w_id}' has missed heartbeats (elapsed={elapsed:.2f}s) and is inactive.")
        return healthy

    def apply_event(self, event: EventEnvelope) -> None:
        """
        Deterministic event reducer updating ephemeral cache states based on canonical ledger entries.
        """
        p = event.payload
        w_id = p.get("worker_id")
        if not w_id:
            return

        now = datetime.now(timezone.utc)

        if event.event_type == "WorkerRegistered":
            meta = WorkerMetadata.from_dict(p["metadata"])
            self._active_workers[w_id] = EphemeralWorkerLiveness(metadata=meta, last_seen_at=now)
            logger.info(f"Worker '{w_id}' registered successfully in ephemeral liveness cache.")

        elif event.event_type == "WorkerHeartbeatRecorded":
            live = self._active_workers.get(w_id)
            if live:
                live.last_seen_at = now
            else:
                # Late heartbeat: rebuild metadata from payload
                meta = WorkerMetadata.from_dict(p["metadata"])
                self._active_workers[w_id] = EphemeralWorkerLiveness(metadata=meta, last_seen_at=now)

        elif event.event_type == "WorkerDrained":
            live = self._active_workers.get(w_id)
            if live:
                live.is_drained = True
            logger.info(f"Worker '{w_id}' marked as DRAINED in ephemeral cache.")

        elif event.event_type == "WorkerExpired":
            self._active_workers.pop(w_id, None)
            logger.warning(f"Worker '{w_id}' removed from active registry (expired).")
