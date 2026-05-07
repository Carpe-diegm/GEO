import pandas as pd
from typing import Dict, Any

VOL_THRESHOLD = 0.02
TREND_THRESHOLD = 0.015
UNCERTAINTY_MARGIN = 0.002

class RegimeEngine:
    @staticmethod
    def detect_hybrid_regime(price: float, sma20: float, sma50: float, atr: float) -> Dict[str, Any]:
        """
        Deterministic Hybrid Regime detection.
        Returns: HIGH_VOL, TRENDING, SIDEWAYS, or UNCERTAIN.
        """
        if pd.isna(price) or pd.isna(sma20) or pd.isna(sma50) or pd.isna(atr) or price <= 0:
            return {"regime": "UNKNOWN", "confidence": 0.0, "method": "hybrid_deterministic"}

        trend_strength = abs(sma20 - sma50) / price
        volatility = atr / price

        # Uncertainty buffers
        if abs(volatility - VOL_THRESHOLD) < UNCERTAINTY_MARGIN or abs(trend_strength - TREND_THRESHOLD) < UNCERTAINTY_MARGIN:
            return {"regime": "UNCERTAIN", "confidence": 0.5, "method": "hybrid_deterministic"}

        if volatility > VOL_THRESHOLD:
            return {"regime": "HIGH_VOL", "confidence": 0.8, "method": "hybrid_deterministic"}
        elif trend_strength > TREND_THRESHOLD:
            return {"regime": "TRENDING", "confidence": 0.8, "method": "hybrid_deterministic"}
        else:
            return {"regime": "SIDEWAYS", "confidence": 0.7, "method": "hybrid_deterministic"}
