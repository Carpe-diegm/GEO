from hypothesis import given, strategies as st
from backend.app.core.governance_dag.types.events import Event

@given(
    st.sampled_from(["PolicyCreated", "PolicyUpdated"]),
    st.integers(min_value=1),
    st.dictionaries(keys=st.text(), values=st.integers())
)
def test_event_identity_stability(event_type, loi, payload):
    """
    Binds to: types/events.py
    """
    e1 = Event(type=event_type, loi=loi, payload=payload)
    e2 = Event(type=event_type, loi=loi, payload=payload)
    assert e1 == e2
