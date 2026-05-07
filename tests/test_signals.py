import pytest
import pandas as pd
from backend.app.core.signals.indicators import IndicatorEngine
from backend.app.core.signals.detectors import SignalDetector

def test_signal_expiry_and_decay():
    signal = {"type": "bullish_crossover", "strength": 1.0, "active": True, "age": 0}
    
    # Simulate 5 candles
    for _ in range(5):
        signal = SignalDetector.process_signal_lifecycle(signal, decay_factor=0.9)
    
    assert signal["active"] is True
    assert signal["age"] == 5
    assert signal["strength"] < 1.0
    assert signal["strength"] >= 0.1 # Should clamp at MIN_SIGNAL_STRENGTH
    
    # Simulate past 10 candles (MAX_SIGNAL_LIFETIME_CANDLES)
    for _ in range(6):
        signal = SignalDetector.process_signal_lifecycle(signal, decay_factor=0.9)
        
    assert signal["active"] is False
    assert signal["invalidation_reason"] == "EXPIRED"

def test_signal_invalidation_opposite():
    signal = {"type": "bullish_crossover", "strength": 1.0, "active": True, "age": 0}
    signal = SignalDetector.process_signal_lifecycle(signal, current_opposite_signal="bearish_crossover")
    
    assert signal["active"] is False
    assert signal["invalidation_reason"] == "OPPOSITE_SIGNAL"
