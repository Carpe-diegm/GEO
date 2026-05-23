from typing import Dict, Any
from backend.app.core.governance_dag.types.events import Event

def is_policy_feedback(intent: Dict[str, Any]) -> bool:
    return intent["type"] in {"INTENT_ALERT"}

def translate_to_policy_event(intent: Dict[str, Any], loi: int) -> Event:
    """
    Converts intent -> event suggestion only.
    Must be explicitly consumed by engine.
    """
    return Event(
        type="PolicyUpdated",
        loi=loi,
        payload={
            "thresholds": {
                "auto_generated": True
            }
        }
    )
