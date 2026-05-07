from typing import List, Literal, Optional
import numpy as np

class RegimeClassifier:
    """
    Lightweight market regime detection.
    Evaluates recent price movement to classify the current market environment.
    """

    def __init__(self):
        pass

    def detect_regime(self, recent_prices: List[float], recent_vols: Optional[List[float]] = None) -> Literal["TRENDING", "SIDEWAYS", "VOLATILE", "LOW_VOL"]:
        """
        Calculates simple regime states based on price series.
        In a real production environment, this would be fed by a dedicated data pipeline.
        
        For this simple MVP:
        - We look at the slope (first vs last)
        - We look at standard deviation (normalized)
        """
        if not recent_prices or len(recent_prices) < 10:
            return "SIDEWAYS" # Default safe assumption
            
        prices = np.array(recent_prices)
        
        # Simple slope calculation (return over the window)
        total_return = (prices[-1] / prices[0]) - 1.0
        
        # Volatility estimation
        returns = np.diff(prices) / prices[:-1]
        std_dev = np.std(returns)
        
        # These thresholds would be calibrated empirically
        TREND_THRESHOLD = 0.005 # 0.5% move in the window
        VOL_THRESHOLD = 0.002   # 0.2% per-period std dev

        is_trending = abs(total_return) > TREND_THRESHOLD
        is_volatile = std_dev > VOL_THRESHOLD
        
        if is_trending and not is_volatile:
            return "TRENDING"
        elif is_trending and is_volatile:
            return "VOLATILE"
        elif not is_trending and not is_volatile:
            return "LOW_VOL"
        else:
            # not trending but volatile
            return "SIDEWAYS"

