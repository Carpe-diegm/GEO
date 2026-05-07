from typing import Dict, Any

MAX_SIGNAL_LIFETIME_CANDLES = 10
MIN_SIGNAL_STRENGTH = 0.1

class SignalDetector:
    @staticmethod
    def calculate_quality_score(alignment_score: float, historical_precision: float, regime: str) -> float:
        w1, w2, w3 = 0.4, 0.4, 0.2
        regime_penalty = 1.0 if regime == "HIGH_VOL" else 0.0
        
        # w3 * regime_penalty is subtracted as a penalty
        quality_score = (w1 * alignment_score) + (w2 * historical_precision) - (w3 * regime_penalty)
        return max(0.0, quality_score)

    @staticmethod
    def detect_crossovers(current_sma_short: float, current_sma_long: float, prev_sma_short: float, prev_sma_long: float, regime: str = "NORMAL", hist_precision: float = 0.5) -> Dict[str, Any]:
        signal = {"type": "none", "strength": 0.0, "active": False, "age": 0, "quality_score": 0.0}
        
        if prev_sma_short <= prev_sma_long and current_sma_short > current_sma_long:
            signal = {"type": "bullish_crossover", "strength": 0.8, "active": True, "age": 0}
        elif prev_sma_short >= prev_sma_long and current_sma_short < current_sma_long:
            signal = {"type": "bearish_crossover", "strength": 0.8, "active": True, "age": 0}
            
        if signal["active"]:
            signal["quality_score"] = SignalDetector.calculate_quality_score(1.0, hist_precision, regime)
            
        return signal

    @staticmethod
    def process_signal_lifecycle(signal: Dict[str, Any], current_opposite_signal: str = None, stop_condition_met: bool = False, decay_factor: float = 0.9) -> Dict[str, Any]:
        if not signal.get("active", False):
            return signal
            
        age = signal.get("age", 0) + 1
        signal["age"] = age

        if age > MAX_SIGNAL_LIFETIME_CANDLES:
            signal["active"] = False
            signal["invalidation_reason"] = "EXPIRED"
            return signal
            
        if stop_condition_met:
            signal["active"] = False
            signal["invalidation_reason"] = "STOP_CONDITION"
            return signal
            
        if current_opposite_signal:
            if ("bullish" in signal["type"] and "bearish" in current_opposite_signal) or \
               ("bearish" in signal["type"] and "bullish" in current_opposite_signal):
                signal["active"] = False
                signal["invalidation_reason"] = "OPPOSITE_SIGNAL"
                return signal

        new_strength = signal.get("strength", 1.0) * decay_factor
        signal["strength"] = max(new_strength, MIN_SIGNAL_STRENGTH)
        
        return signal
