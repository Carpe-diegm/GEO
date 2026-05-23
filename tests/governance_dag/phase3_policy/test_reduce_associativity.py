from hypothesis import given, strategies as st
from backend.app.core.governance_dag.types.events import Event
from backend.app.core.governance_dag.policy.reducer import reduce_policy
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_reduce_associativity(events):
    if len(events) < 3:
        return
    split1 = len(events) // 3
    split2 = 2 * len(events) // 3
    
    A = events[:split1]
    B = events[split1:split2]
    C = events[split2:]
    
    # (A + B) + C
    ab = reduce_policy(None, A + B)
    res1 = reduce_policy(ab, C)
    
    # A + (B + C)
    a = reduce_policy(None, A)
    res2 = reduce_policy(a, B + C)
    
    assert res1 == res2
