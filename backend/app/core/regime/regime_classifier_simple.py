class RegimeClassifierSimple:
    """
    Phase 11A: Simple Regime Observer (Observe-Only).
    Categorizes the market state into NORMAL, VOLATILE, or STRESSED based on 
    instantaneous spread and queue wait telemetry.
    """
    def classify(self, spread_bps: float, queue_wait_ms: float):
        # STRESSED: extreme liquidity/latency pressure
        if spread_bps > 6.0 or queue_wait_ms > 40:
            return "STRESSED", float(max(spread_bps, queue_wait_ms))

        # VOLATILE: elevated pressure
        if spread_bps >= 4.5 or queue_wait_ms >= 25:
            return "VOLATILE", float(max(spread_bps, queue_wait_ms))

        # NORMAL: baseline operating conditions
        return "NORMAL", float(max(spread_bps, queue_wait_ms))
