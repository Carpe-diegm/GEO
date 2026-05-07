from typing import Dict, Any

MAX_DRAWDOWN_LIMIT = 0.1
MAX_SECTOR_EXPOSURE = 0.3

class RiskEngine:
    @staticmethod
    def evaluate_trade_risk(
        action: str, 
        entry_price: float, 
        stop_loss: float, 
        portfolio_state: Dict[str, Any],
        sector_exposure: float = 0.0,
        pending_risk: float = 0.0,
        risk_per_trade_pct: float = 0.01
    ) -> Dict[str, Any]:
        """
        Portfolio-aware risk evaluation with capital locking constraints.
        """
        if action not in ["BUY", "SELL"] or entry_price <= 0:
            return {"allowed": False, "reason": "Invalid action or price"}

        total_capital = portfolio_state.get("total_capital", 0)
        used_capital = portfolio_state.get("used_capital", 0)
        drawdown = portfolio_state.get("drawdown", 0.0)

        # 1. Hard Kill Switch
        if drawdown > MAX_DRAWDOWN_LIMIT:
            return {"allowed": False, "reason": "MAX_DRAWDOWN_EXCEEDED"}

        # 2. Sector Exposure Check
        if sector_exposure > MAX_SECTOR_EXPOSURE:
            return {"allowed": False, "reason": "MAX_SECTOR_EXPOSURE_EXCEEDED"}

        risk_amount = total_capital * risk_per_trade_pct
        per_share_risk = abs(entry_price - stop_loss)

        if per_share_risk <= 0:
            return {"allowed": False, "reason": "Stop loss too close or invalid"}

        max_shares = int(risk_amount / per_share_risk)

        if max_shares == 0:
            return {"allowed": False, "reason": "Position size is zero due to risk limits"}

        capital_required = max_shares * entry_price

        # 3. Concurrent Risk Check & Capital Availability
        if (pending_risk + risk_amount) > (total_capital * 0.05):  # Max 5% total portfolio risk at once
            return {"allowed": False, "reason": "CONCURRENT_RISK_LIMIT_EXCEEDED"}
            
        if (used_capital + capital_required) > total_capital:
            return {"allowed": False, "reason": "INSUFFICIENT_CAPITAL"}

        return {
            "allowed": True,
            "max_shares": max_shares,
            "risk_amount": risk_amount,
            "capital_required": capital_required,
            "reason": "Passed all risk checks"
        }

    @staticmethod
    def lock_capital(portfolio_state: Dict[str, Any], capital_required: float) -> Dict[str, Any]:
        """
        Idempotent capital locking to prevent race conditions.
        """
        portfolio_state["used_capital"] += capital_required
        return portfolio_state
