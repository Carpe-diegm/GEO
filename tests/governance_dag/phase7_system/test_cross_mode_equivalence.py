from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from backend.app.core.governance_dag.chaos.loi_generator import generate_chaos
from backend.app.core.governance_dag.chaos.modes import ChaosMode
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_cross_mode_equivalence(events):
    base_res = GovernanceEngine().run(events)
    
    for mode in ChaosMode:
        chaos_events = generate_chaos(events, mode)
        chaos_res = GovernanceEngine().run(chaos_events)
        assert base_res["final_state"] == chaos_res["final_state"]
