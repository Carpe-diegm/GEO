from backend.app.core.governance_dag.loi.sequencer import assign_loi

def get_current_loi() -> int:
    """
    Phase 1 simplification:
    LOI clock == next assigned LOI placeholder.
    (We do NOT introduce real time abstraction yet)
    """
    return assign_loi(object())
