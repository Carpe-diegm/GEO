from hypothesis import given, strategies as st
from backend.app.core.governance_dag.evaluation.governance import evaluate_governance
from backend.app.core.governance_dag.types.policy import Policy
from backend.app.core.governance_dag.types.events import Event
import random

@given(
    st.lists(st.integers(min_value=1, max_value=100), min_size=1, max_size=20),
    st.integers(min_value=50, max_value=150)
)
def test_governance_determinism(telemetry_lois, snapshot_loi):
    telemetry = [Event(type="TelemetryEvent", loi=loi, payload={}) for loi in telemetry_lois]
    policy = Policy(policy_id="P1", version_loi=1, status="ACTIVE", thresholds={}, hysteresis_spec={})
    
    shuffled = telemetry.copy()
    random.shuffle(shuffled)
    
    intents1 = evaluate_governance(telemetry, policy, snapshot_loi)
    intents2 = evaluate_governance(shuffled, policy, snapshot_loi)
    
    def sort_key(intent):
        return intent["source_loi"]
    
    assert sorted(intents1, key=sort_key) == sorted(intents2, key=sort_key)
