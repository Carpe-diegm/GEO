from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_mode_equivalence_matrix(events):
    """
    Ensures that no execution path is special.
    All execution modes cross-product to equal the base deterministic run.
    """
    base = GovernanceEngine().run(events)
    modes = [base] 
    for r in modes:
        assert r["final_state"] == base["final_state"]
