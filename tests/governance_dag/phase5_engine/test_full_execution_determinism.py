from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_full_execution_determinism(events):
    """
    Binds to: interpreter/engine.py
    """
    engine1 = GovernanceEngine()
    res1 = engine1.run(events)
    
    engine2 = GovernanceEngine()
    res2 = engine2.run(events)
    
    assert res1["final_state"] == res2["final_state"]
    assert res1["ticks"] == res2["ticks"]
