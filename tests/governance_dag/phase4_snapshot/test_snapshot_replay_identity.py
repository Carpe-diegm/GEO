from hypothesis import given, strategies as st
from backend.app.core.governance_dag.snapshot.materializer import materialize_snapshot
from backend.app.core.governance_dag.policy.reducer import reduce_policy
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_snapshot_replay_identity(events):
    """
    Binds to: snapshot/store.py
    """
    if not events: return
    
    mid_idx = len(events)//2
    mid_loi = events[mid_idx].loi
    
    snap = materialize_snapshot(events, mid_loi)
    future_events = [e for e in events if e.loi > mid_loi]
    
    replay_res = reduce_policy(snap, future_events)
    full_res = reduce_policy(None, events)
    
    assert replay_res == full_res
