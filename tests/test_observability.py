import pytest
from backend.app.core.decision.engine import DecisionEngine
from backend.app.core.signals.detectors import SignalDetector
from backend.app.core.news.scorer import NewsScorer

def test_decision_engine_consensus_rule():
    # Test Rule 6: No Trade Without Full System Consensus
    decision = DecisionEngine.compute_decision(
        symbol="TCS",
        timeframe="1m",
        signals=[{"type": "bullish_crossover", "strength": 0.9, "quality_score": 0.8, "active": True}],
        regime={"regime": "TRENDING"},
        risk_profile={"allowed": False, "reason": "MAX_DRAWDOWN"}, # Consensus Breaker
        circuit_breaker_state={"allowed": True},
        decision_latency_ms=50.0,
        news_impact=0.0
    )
    assert decision["action"] == "HOLD"
    assert "RISK_REJECTED: MAX_DRAWDOWN" in decision["reason_codes"]

def test_decision_latency_hard_limit():
    decision = DecisionEngine.compute_decision(
        symbol="INFY",
        timeframe="1m",
        signals=[{"type": "bullish_crossover", "strength": 0.9, "quality_score": 0.8, "active": True}],
        regime={"regime": "TRENDING"},
        risk_profile={"allowed": True},
        circuit_breaker_state={"allowed": True},
        decision_latency_ms=4000.0, # > 3s (FORCE HOLD)
        news_impact=0.0
    )
    assert decision["action"] == "HOLD"
    assert "LATENCY_FORCE_HOLD" in decision["reason_codes"]

def test_signal_quality_score():
    score = SignalDetector.calculate_quality_score(1.0, 0.8, "HIGH_VOL")
    # w1(0.4)*1.0 + w2(0.4)*0.8 - w3(0.2)*1.0 = 0.4 + 0.32 - 0.2 = 0.52
    assert abs(score - 0.52) < 0.001

def test_news_impact_window():
    # Window limit is 24h
    impact_inside = NewsScorer.calculate_impact(base_score=0.5, time_delta_hours=12.0)
    assert impact_inside > 0.0
    
    impact_outside = NewsScorer.calculate_impact(base_score=0.5, time_delta_hours=48.0)
    assert impact_outside == 0.0 # Discarded outside window
