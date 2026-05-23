from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_end_to_end_determinism(events):
    res_base = GovernanceEngine().run(events)
    res_repeat = GovernanceEngine().run(events)
    assert res_base["final_state"] == res_repeat["final_state"]
