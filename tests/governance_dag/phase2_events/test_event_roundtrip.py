from hypothesis import given, strategies as st
from backend.app.core.governance_dag.types.events import Event
import json

@given(
    st.sampled_from(["PolicyCreated", "PolicyUpdated", "PolicySuspended"]),
    st.integers(min_value=1),
    st.dictionaries(keys=st.text(), values=st.integers())
)
def test_event_roundtrip(event_type, loi, payload):
    """
    Binds to: types/events.py
    """
    e1 = Event(type=event_type, loi=loi, payload=payload)
    serialized = json.dumps({"type": e1.type, "loi": e1.loi, "payload": e1.payload})
    data = json.loads(serialized)
    e2 = Event(type=data["type"], loi=data["loi"], payload=data["payload"])
    assert e1 == e2
