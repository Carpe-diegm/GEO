import time
from enum import Enum
from typing import List, Tuple, Dict, Any, Optional

class ExecutionLifecycleState(Enum):
    RESERVED = "RESERVED"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    RELEASED = "RELEASED"

VALID_TRANSITIONS: Dict[ExecutionLifecycleState, List[ExecutionLifecycleState]] = {
    ExecutionLifecycleState.RESERVED: [
        ExecutionLifecycleState.APPROVED,
        ExecutionLifecycleState.RELEASED
    ],
    ExecutionLifecycleState.APPROVED: [
        ExecutionLifecycleState.EXECUTING,
        ExecutionLifecycleState.CANCELLED,
        ExecutionLifecycleState.RELEASED
    ],
    ExecutionLifecycleState.EXECUTING: [
        ExecutionLifecycleState.ACKNOWLEDGED,
        ExecutionLifecycleState.REJECTED,
        ExecutionLifecycleState.CANCELLED
    ],
    ExecutionLifecycleState.ACKNOWLEDGED: [
        ExecutionLifecycleState.PARTIALLY_FILLED,
        ExecutionLifecycleState.FILLED,
        ExecutionLifecycleState.CANCELLED,
        ExecutionLifecycleState.REJECTED
    ],
    ExecutionLifecycleState.PARTIALLY_FILLED: [
        ExecutionLifecycleState.PARTIALLY_FILLED,
        ExecutionLifecycleState.FILLED,
        ExecutionLifecycleState.CANCELLED
    ],
    # FILLED is terminal execution state. Capital only released through portfolio/unwind flows.
    ExecutionLifecycleState.FILLED: [],
    # CANCELLED & REJECTED release capital back to cash buffer
    ExecutionLifecycleState.CANCELLED: [
        ExecutionLifecycleState.RELEASED
    ],
    ExecutionLifecycleState.REJECTED: [
        ExecutionLifecycleState.RELEASED
    ],
    ExecutionLifecycleState.RELEASED: []
}

class ExecutionStateMachine:
    """
    Formal state machine governing allocation lifecycle transitions.
    """
    def __init__(
        self,
        initial_state: ExecutionLifecycleState = ExecutionLifecycleState.RESERVED,
        allocation_plan_id: Optional[str] = None
    ):
        self.allocation_plan_id = allocation_plan_id
        self.current_state = initial_state
        self.transition_history: List[Tuple[ExecutionLifecycleState, ExecutionLifecycleState, float]] = []

    def transition(self, target_state: ExecutionLifecycleState) -> bool:
        """
        Transitions the state machine to target_state.
        Raises ValueError if transition is illegal.
        """
        allowed = VALID_TRANSITIONS.get(self.current_state, [])
        if target_state not in allowed:
            raise ValueError(
                f"Illegal state transition from {self.current_state.name} to {target_state.name} "
                f"for allocation plan {self.allocation_plan_id}"
            )
        
        from_state = self.current_state
        self.current_state = target_state
        self.transition_history.append((from_state, target_state, time.time()))
        return True

    def to_dict(self) -> dict:
        return {
            "allocation_plan_id": self.allocation_plan_id,
            "current_state": self.current_state.value,
            "transition_history": [
                (from_st.value, to_st.value, ts)
                for from_st, to_st, ts in self.transition_history
            ]
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ExecutionStateMachine":
        sm = cls(
            initial_state=ExecutionLifecycleState(data["current_state"]),
            allocation_plan_id=data.get("allocation_plan_id")
        )
        sm.transition_history = [
            (ExecutionLifecycleState(from_st), ExecutionLifecycleState(to_st), ts)
            for from_st, to_st, ts in data.get("transition_history", [])
        ]
        return sm
