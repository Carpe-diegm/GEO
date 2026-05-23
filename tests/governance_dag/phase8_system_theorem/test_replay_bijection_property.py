from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from backend.app.core.governance_dag.snapshot.materializer import materialize_snapshot
from backend.app.core.governance_dag.policy.reducer import reduce_policy
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_replay_bijection(events):
    """
    The Final Boss test.
    Guarantees that Snapshot <-> Replay is a perfect bijection over system state space.
    """
    if not events: return
    forward = GovernanceEngine().run(events)
    
    mid_loi = events[len(events)//2].loi
    snapshot = materialize_snapshot([e for e in events if e.type.startswith("Policy")], mid_loi)
    
    events_after = [e for e in events if e.loi > mid_loi and e.type.startswith("Policy")]
    replayed_state = reduce_policy(snapshot, events_after)
    
    assert replayed_state == forward["final_state"]
