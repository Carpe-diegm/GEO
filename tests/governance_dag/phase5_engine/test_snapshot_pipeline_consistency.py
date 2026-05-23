from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from backend.app.core.governance_dag.snapshot.materializer import materialize_snapshot
from tests.governance_dag.phase3_policy.test_policy_compositionality import policy_events

@given(policy_events())
def test_snapshot_pipeline_consistency(events):
    """
    Binds to: interpreter/engine.py
    """
    if not events: return
    engine = GovernanceEngine()
    res = engine.run(events)
    
    mid_loi = events[len(events)//2].loi
    if mid_loi in res["snapshots"]:
        engine_snap = res["snapshots"][mid_loi]
        raw_snap = materialize_snapshot([e for e in events if e.type.startswith("Policy")], mid_loi)
        assert engine_snap == raw_snap
