from typing import List, Optional
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.types.policy import Policy
from backend.app.core.governance_dag.policy.reducer import reduce_policy

def materialize_snapshot(events: List[Event], loi: int) -> Optional[Policy]:
    """
    Builds a deterministic snapshot at a given LOI.
    """
    filtered = [e for e in events if e.loi <= loi]
    return reduce_policy(None, filtered)

def snapshot_at(events: List[Event], loi: int, cached: Optional[Policy] = None) -> Optional[Policy]:
    """
    Optional optimization hook for future caching layer.
    Must NOT change semantics.
    """
    if cached is not None:
        return cached
    return materialize_snapshot(events, loi)
