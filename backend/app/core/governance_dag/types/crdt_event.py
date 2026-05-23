from dataclasses import dataclass, field
from typing import Dict, Any, FrozenSet

@dataclass(frozen=True)
class CRDTEvent:
    """
    Canonical event in the Governance DAG CmRDT system.
    This is the atomic unit of causal truth.
    """
    id: str
    actor: str
    type: str
    payload: Dict[str, Any]

    vector_clock: Dict[str, int] = field(default_factory=dict)
    parents: FrozenSet[str] = field(default_factory=frozenset)

    def causal_depth(self) -> int:
        return len(self.parents)
