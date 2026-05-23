from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from backend.app.core.governance_dag.chaos.loi_generator import generate_chaos
from backend.app.core.governance_dag.chaos.modes import ChaosMode
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_chaos_invariance_under_all_modes(events):
    """
    Final lock: chaos closure test asserting that all transformations are 
    equivalent to the base deterministic execution.
    """
    base = GovernanceEngine().run(events)
    for mode in ChaosMode:
        chaotic_variant = generate_chaos(events, mode)
        chaotic_res = GovernanceEngine().run(chaotic_variant)
        assert chaotic_res["final_state"] == base["final_state"]
