from collections import deque

class RegimeClassifierSimple:
    """
    Phase 12A: Regime Observer (Observe-Only Smoothing).
    Uses a rolling window of the last 10 intents to smooth market state labels.
    """
    def __init__(self):
        self._history = deque(maxlen=10)
        self._priority = {"NORMAL": 0, "VOLATILE": 1, "STRESSED": 2}

    def _classify_instant(self, spread_bps: float, queue_wait_ms: float) -> str:
        # Instantaneous 3-state logic from Phase 11A
        if spread_bps > 6.0 or queue_wait_ms > 40:
            return "STRESSED"
        if spread_bps >= 4.5 or queue_wait_ms >= 25:
            return "VOLATILE"
        return "NORMAL"

    def classify(self, spread_bps: float, queue_wait_ms: float) -> dict:
        # 1. Instantaneous Classification
        instant_state = self._classify_instant(spread_bps, queue_wait_ms)
        self._history.append(instant_state)

        # 2. Mode-based Smoothing (Last 10 intents)
        counts = {
            "NORMAL": self._history.count("NORMAL"),
            "VOLATILE": self._history.count("VOLATILE"),
            "STRESSED": self._history.count("STRESSED"),
        }

        # 3. Tie-break rule: Prefer the "worst" state for institutional conservatism
        max_count = max(counts.values())
        candidates = [k for k, v in counts.items() if v == max_count]
        smoothed_state = max(candidates, key=lambda x: self._priority[x])

        return {
            "instant_state": instant_state,
            "smoothed_state": smoothed_state,
            "vol_bucket": float(max(spread_bps, queue_wait_ms))
        }
