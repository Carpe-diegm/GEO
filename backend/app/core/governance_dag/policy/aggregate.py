from dataclasses import dataclass
from typing import Optional, List
from backend.app.core.governance_dag.types.policy import Policy
from backend.app.core.governance_dag.policy.reducer import reduce_policy

@dataclass
class PolicyAggregate:
    """
    Represents a policy as a reducible algebraic structure.
    """
    state: Optional[Policy] = None

    def apply(self, events: List) -> "PolicyAggregate":
        self.state = reduce_policy(self.state, events)
        return self
