import pandas as pd
from typing import Dict, Any

class IndicatorEngine:
    @staticmethod
    def calculate_sma(series: pd.Series, period: int, mode: str = "batch", last_state: Dict[str, Any] = None) -> pd.Series:
        if mode == "batch":
            return series.rolling(window=period).mean()
        elif mode == "incremental":
            # For incremental, we'd pull last_state from Redis
            # This is a stub for the architecture logic
            if last_state is None:
                raise ValueError("last_state is required for incremental mode")
            # Logic to update SMA with single new point
            # new_sma = last_sma + (new_val - old_val)/period
            return pd.Series([last_state.get("last_sma", 0.0)]) # Stub
        else:
            raise ValueError(f"Unknown mode: {mode}")

    @staticmethod
    def calculate_rsi(series: pd.Series, period: int = 14, mode: str = "batch", last_state: Dict[str, Any] = None) -> pd.Series:
        if mode == "batch":
            delta = series.diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
            rs = gain / loss
            return 100 - (100 / (1 + rs))
        elif mode == "incremental":
            return pd.Series([last_state.get("last_rsi", 50.0)]) # Stub

    @staticmethod
    def calculate_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14, mode: str = "batch", last_state: Dict[str, Any] = None) -> pd.Series:
        if mode == "batch":
            tr1 = high - low
            tr2 = (high - close.shift()).abs()
            tr3 = (low - close.shift()).abs()
            tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
            return tr.rolling(window=period).mean()
        elif mode == "incremental":
            return pd.Series([last_state.get("last_atr", 0.0)]) # Stub
