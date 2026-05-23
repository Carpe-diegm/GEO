from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from backend.app.core.governance_dag.chaos.loi_generator import generate_chaos
from backend.app.core.governance_dag.chaos.modes import ChaosMode
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events(), st.sampled_from(list(ChaosMode)))
def test_chaos_resilience(events, mode):
    chaos_events = generate_chaos(events, mode)
    chaos_res = GovernanceEngine().run(chaos_events)
    assert "final_state" in chaos_res
