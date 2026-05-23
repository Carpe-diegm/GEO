from typing import List, Dict, Any
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.policy.reducer import reduce_policy
from backend.app.core.governance_dag.snapshot.materializer import materialize_snapshot
from backend.app.core.governance_dag.snapshot.store import SnapshotStore

class GovernanceEngine:
    """
    Canonical deterministic interpreter over LOI-ordered event streams.
    """
    def __init__(self):
        self.snapshot_store = SnapshotStore()
        self.policy_buffer: List[Event] = []
        self.telemetry_buffer: List[Event] = []
        self.intent_output: List[Any] = []
        self.tick_log: List[int] = []

    def advance_loi(self, event: Event) -> int:
        return event.loi

    def run(self, events: List[Event]) -> Dict[str, Any]:
        current_state = None

        for event in events:
            loi = self.advance_loi(event)

            if event.type in {"PolicyCreated", "PolicyUpdated", "PolicySuspended"}:
                self.policy_buffer.append(event)
                # Pure fold over entire buffer to avoid double application
                current_state = reduce_policy(None, self.policy_buffer)
                
                snapshot = materialize_snapshot(self.policy_buffer, loi)
                self.snapshot_store.save(loi, snapshot)

            elif event.type == "TelemetryEvent":
                self.telemetry_buffer.append(event)

            elif event.type == "LogicalTickIssued":
                self.tick_log.append(loi)

        return {
            "final_state": current_state,
            "ticks": self.tick_log,
            "snapshots": self.snapshot_store._store,
        }
