from typing import List, Optional
from dataclasses import replace

from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.types.policy import Policy

def reduce_policy(initial_state: Optional[Policy], events: List[Event]) -> Policy:
    state = initial_state

    for event in events:
        if event.type == "PolicyCreated":
            state = Policy(
                policy_id=event.payload["policy_id"],
                version_loi=event.loi,
                status="ACTIVE",
                thresholds=event.payload.get("thresholds", {}),
                hysteresis_spec=event.payload.get("hysteresis_spec", {}),
            )
        elif event.type == "PolicyUpdated":
            if state is None:
                raise ValueError("PolicyUpdated without initialization")
            state = replace(
                state,
                version_loi=event.loi,
                thresholds={**state.thresholds, **event.payload.get("thresholds", {})},
                hysteresis_spec={**state.hysteresis_spec, **event.payload.get("hysteresis_spec", {})},
            )
        elif event.type == "PolicySuspended":
            if state is None:
                raise ValueError("PolicySuspended without initialization")
            state = replace(
                state,
                version_loi=event.loi,
                status="SUSPENDED",
            )
    return state
