import pytest
from backend.app.core.risk.engine import RiskEngine

def test_portfolio_drawdown_kill_switch():
    result = RiskEngine.evaluate_trade_risk(
        action="BUY",
        entry_price=100.0,
        stop_loss=90.0,
        portfolio_state={"total_capital": 10000, "drawdown": 0.15} # 15% drawdown
    )
    assert result["allowed"] is False
    assert result["reason"] == "MAX_DRAWDOWN_EXCEEDED"

def test_concurrent_risk_limit():
    result = RiskEngine.evaluate_trade_risk(
        action="BUY",
        entry_price=100.0,
        stop_loss=90.0,
        portfolio_state={"total_capital": 10000},
        pending_risk=500.0, # 5% already at risk
        risk_per_trade_pct=0.01 # Wants another 1%
    )
    assert result["allowed"] is False
    assert result["reason"] == "CONCURRENT_RISK_LIMIT_EXCEEDED"
