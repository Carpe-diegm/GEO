from hypothesis import given, strategies as st
from backend.app.core.governance_dag.interpreter.engine import GovernanceEngine
from backend.app.core.governance_dag.types.events import Event

@given(st.lists(st.integers(min_value=1, max_value=100)))
def test_tick_consistency(lois):
    """
    Binds to: tick/generator.py
    """
    events = [Event(type="LogicalTickIssued", loi=loi, payload={}) for loi in sorted(set(lois))]
    engine = GovernanceEngine()
    res = engine.run(events)
    assert res["ticks"] == [e.loi for e in events]
