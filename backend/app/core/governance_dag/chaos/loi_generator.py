from typing import List
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.chaos.modes import ChaosMode

def generate_chaos(events: List[Event], mode: ChaosMode) -> List[Event]:
    if mode == ChaosMode.CLUSTER_COLLAPSE:
        return sorted(events, key=lambda e: e.loi % 3)
    if mode == ChaosMode.SPARSE_EXPLOSION:
        return sorted(events, key=lambda e: e.loi * 1000)
    if mode == ChaosMode.BURST_INTERLEAVING:
        return sorted(events, key=lambda e: (e.loi, hash(e.type)))
    if mode == ChaosMode.FEEDBACK_AMPLIFICATION:
        return events + events[::-1]
    if mode == ChaosMode.SNAPSHOT_EDGE:
        return sorted(events, key=lambda e: e.loi + (0.1 if e.type == "PolicyUpdated" else 0))
    return events
