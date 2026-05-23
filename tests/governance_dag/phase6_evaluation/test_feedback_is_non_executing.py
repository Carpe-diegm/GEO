from backend.app.core.governance_dag.engine.feedback import is_policy_feedback, translate_to_policy_event
from backend.app.core.governance_dag.types.events import Event

def test_feedback_is_non_executing():
    intent = {
        "type": "INTENT_ALERT",
        "source_loi": 10,
        "policy_id": "P1"
    }
    assert is_policy_feedback(intent) == True
    
    event = translate_to_policy_event(intent, loi=15)
    assert isinstance(event, Event)
    assert event.type == "PolicyUpdated"
    assert event.loi == 15
    assert event.payload["thresholds"]["auto_generated"] == True
