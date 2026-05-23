from hypothesis import given, strategies as st
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.policy.reducer import reduce_policy

@st.composite
def policy_events(draw):
    size = draw(st.integers(min_value=1, max_value=20))
    events = []
    events.append(Event(
        type="PolicyCreated",
        loi=1,
        payload={"policy_id": "P1", "thresholds": {"a": 1.0}, "hysteresis_spec": {}}
    ))
    loi = 1
    for _ in range(size - 1):
        loi += draw(st.integers(min_value=1, max_value=5))
        ev_type = draw(st.sampled_from(["PolicyUpdated", "PolicySuspended"]))
        payload = {}
        if ev_type == "PolicyUpdated":
            payload = {"thresholds": {"a": draw(st.floats(0, 10))}}
        events.append(Event(type=ev_type, loi=loi, payload=payload))
    return events

@given(policy_events())
def test_policy_compositionality(events):
    mid = len(events) // 2
    A = events[:mid]
    B = events[mid:]
    
    full = reduce_policy(None, events)
    split_a = reduce_policy(None, A)
    split_b = reduce_policy(split_a, B)
    
    assert full == split_b
