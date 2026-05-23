from hypothesis import given, strategies as st
from backend.app.core.governance_dag.snapshot.materializer import materialize_snapshot
from backend.app.core.governance_dag.policy.reducer import reduce_policy
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_snapshot_equivalence(events):
    """
    Binds to: snapshot/materializer.py
    """
    if not events: return
    mid_loi = events[len(events)//2].loi
    
    snap = materialize_snapshot(events, mid_loi)
    
    filtered = [e for e in events if e.loi <= mid_loi]
    reduced = reduce_policy(None, filtered)
    
    assert snap == reduced
