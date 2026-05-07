class SlippageModel:
    def __init__(self):
        self.coefficient = 0.05 # Baseline dynamic adjustment

    def estimate(self, intent, market_snapshot) -> float:
        """
        Calculates dynamic slippage based on volume, volatility, and order size.
        """
        qty = getattr(intent, "qty", intent.get("qty", 1) if isinstance(intent, dict) else 1)
        
        volatility_penalty = market_snapshot.get("volatility", 1.0) * self.coefficient
        size_penalty = (qty / max(market_snapshot.get("avg_volume_5min", 1000), 1)) * 0.1
        
        return volatility_penalty + size_penalty

    def update(self, predicted: float, actual: float):
        """
        Execution Feedback Loop: Adjust coefficient dynamically.
        """
        error = actual - predicted
        self.coefficient += 0.01 * error
