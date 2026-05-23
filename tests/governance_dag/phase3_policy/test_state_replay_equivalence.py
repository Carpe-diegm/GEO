from hypothesis import given, strategies as st
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.policy.reducer import reduce_policy
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_state_replay_equivalence(events):
    for i in range(1, len(events)):
        A = events[:i]
        B = events[i:]
        
        snapshot_state = reduce_policy(None, A)
        replayed = reduce_policy(snapshot_state, B)
        
        full = reduce_policy(None, events)
        assert replayed == full
