_counter = 0

def reset_loi():
    """
    ONLY for tests.
    Resets deterministic state.
    """
    global _counter
    _counter = 0

def assign_loi(event) -> int:
    """
    Phase 1 guarantee:
    - monotonic
    - unique
    - deterministic
    """
    global _counter
    _counter += 1
    return _counter
