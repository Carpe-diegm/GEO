from typing import Dict, Optional
from backend.app.core.governance_dag.types.policy import Policy

class SnapshotStore:
    """
    LOI-indexed immutable snapshot registry.
    """
    def __init__(self):
        self._store: Dict[int, Policy] = {}

    def save(self, loi: int, snapshot: Policy) -> None:
        self._store[loi] = snapshot

    def get(self, loi: int) -> Policy:
        return self._store[loi]

    def latest_before(self, loi: int) -> Optional[Policy]:
        valid_keys = [k for k in self._store.keys() if k <= loi]
        if not valid_keys:
            return None
        return self._store[max(valid_keys)]
