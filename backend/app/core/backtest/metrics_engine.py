from typing import List, Dict, Any
import numpy as np

class MetricsEngine:
    @staticmethod
    def compute_regime_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Split and evaluate performance by entry_regime.
        """
        regimes = ["TRENDING", "SIDEWAYS", "HIGH_VOL", "UNCERTAIN"]
        report = {}
        
        for regime in regimes:
            regime_trades = [t for t in trades if t["entry_regime"] == regime]
            report[regime] = MetricsEngine.compute_core_metrics(regime_trades)
            
        return report

    @staticmethod
    def compute_core_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not trades:
            return {"trades": 0, "win_rate": 0.0, "profit_factor": 0.0, "expectancy": 0.0, "avg_win": 0.0, "avg_loss": 0.0}

        pnls = [t["realized_pnl"] for t in trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        
        win_rate = len(wins) / len(pnls) if pnls else 0.0
        
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
        
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
        
        expectancy = (win_rate * avg_win) - ((1 - win_rate) * avg_loss)

        # Simplified Sharpe (Assuming 0% risk free rate, daily periods)
        returns = np.array(pnls) / 10000.0 # Stub denominator
        sharpe = (np.mean(returns) / np.std(returns)) * np.sqrt(252) if len(returns) > 1 and np.std(returns) > 0 else 0.0

        return {
            "trades": len(trades),
            "win_rate": round(win_rate, 3),
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "profit_factor": round(profit_factor, 2),
            "expectancy": round(expectancy, 2),
            "sharpe_ratio": round(sharpe, 2)
        }
