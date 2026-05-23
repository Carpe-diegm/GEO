from typing import List, Dict, Any
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.types.policy import Policy

def evaluate_governance(
    telemetry: List[Event],
    policy_snapshot: Policy,
    loi: int
) -> List[Dict[str, Any]]:
    intents: List[Dict[str, Any]] = []

    for t in telemetry:
        if t.loi > loi:
            continue

        if t.type == "TelemetryEvent":
            if policy_snapshot.status == "ACTIVE":
                intents.append({
                    "type": "INTENT_ALERT",
                    "source_loi": t.loi,
                    "policy_id": policy_snapshot.policy_id,
                })

        if policy_snapshot.status == "SUSPENDED":
            intents.append({
                "type": "INTENT_SUPPRESSED",
                "source_loi": t.loi,
                "policy_id": policy_snapshot.policy_id,
            })

    return intents
