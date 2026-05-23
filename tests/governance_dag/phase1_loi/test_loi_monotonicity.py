from hypothesis import given, strategies as st
from backend.app.core.governance_dag.loi.sequencer import assign_loi

@given(st.lists(st.integers(), min_size=1, max_size=100))
def test_loi_monotonicity(events):
    """
    Binds to: loi/sequencer.py
    """
    lois = [assign_loi(e) for e in events]
    for i in range(1, len(lois)):
        assert lois[i] > lois[i - 1]
