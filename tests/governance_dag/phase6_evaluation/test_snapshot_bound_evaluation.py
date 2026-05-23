from hypothesis import given, strategies as st
from backend.app.core.governance_dag.evaluation.governance import evaluate_governance
from backend.app.core.governance_dag.types.policy import Policy
from backend.app.core.governance_dag.types.events import Event

@given(
    st.lists(st.integers(min_value=1, max_value=200), min_size=1, max_size=50),
    st.integers(min_value=50, max_value=150)
)
def test_snapshot_bound_evaluation(telemetry_lois, snapshot_loi):
    telemetry = [Event(type="TelemetryEvent", loi=loi, payload={}) for loi in telemetry_lois]
    policy = Policy(policy_id="P1", version_loi=1, status="ACTIVE", thresholds={}, hysteresis_spec={})
    
    intents = evaluate_governance(telemetry, policy, snapshot_loi)
    
    for intent in intents:
        assert intent["source_loi"] <= snapshot_loi
