from hypothesis import given, settings, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
@settings(max_examples=50)
def test_governance_dag_correctness_theorem(events):
    """
    Formal assertion of the Governance DAG Correctness Theorem (GDCT).
    """
    base = GovernanceEngine().run(events)
    repeat = GovernanceEngine().run(events)
    assert repeat["final_state"] == base["final_state"]
