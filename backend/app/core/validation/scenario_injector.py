import random

class ScenarioInjector:

    def inject(self, market_snapshot, scenario):
        if scenario == "HIGH_LATENCY":
            market_snapshot["latency"] = 1000

        elif scenario == "SPREAD_SPIKE":
            market_snapshot["spread"] *= 3

        elif scenario == "PARTIAL_FILL_STORM":
            market_snapshot["liquidity"] *= 0.3

        return market_snapshot
