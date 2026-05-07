from datetime import datetime, timedelta, timezone
from typing import List, Any


class RollingMetrics:
    """
    All rolling windows computed here from persisted validation_logs.
    Promotion gate reads ONLY the output of this layer — never raw paper_trades.
    """

    # ── window slicers ──────────────────────────────────────────────────────

    def filter_active_policy(self, trades: List[Any]) -> List[Any]:
        """Excludes trades marked as OBSERVE_ONLY from promotion-critical windows."""
        return [
            t for t in trades
            if (getattr(t, "execution_policy", "ACTIVE") or 
                (t.get("execution_policy") if isinstance(t, dict) else "ACTIVE")) == "ACTIVE"
        ]

    def last_n_trades(self, trades: List[Any], n: int = 50, include_observe_only: bool = False) -> List[Any]:
        active_trades = trades if include_observe_only else self.filter_active_policy(trades)
        return active_trades[-n:]

    def last_1_day(self, trades: List[Any], include_observe_only: bool = False) -> List[Any]:
        active_trades = trades if include_observe_only else self.filter_active_policy(trades)
        cutoff = datetime.now(timezone.utc) - timedelta(days=1)
        return [t for t in active_trades if self._ts(t) >= cutoff]

    def last_5_sessions(self, trades: List[Any], include_observe_only: bool = False) -> List[Any]:
        active_trades = trades if include_observe_only else self.filter_active_policy(trades)
        cutoff = datetime.now(timezone.utc) - timedelta(days=5)
        return [t for t in active_trades if self._ts(t) >= cutoff]

    def _ts(self, t: Any) -> datetime:
        ts = getattr(t, "created_at", None) or (
            t.get("created_at") if isinstance(t, dict) else None
        )
        if isinstance(ts, str):
            return datetime.fromisoformat(ts)
        return ts or datetime.min.replace(tzinfo=timezone.utc)

    # ── aggregate helpers ───────────────────────────────────────────────────

    def reality_gap(self, backtest_pnl: float, paper_pnl: float) -> float:
        """
        Normalised reality gap.
        Computed against time-aligned trade pairs (see ValidationMetrics.time_aligned_gap).
        """
        if backtest_pnl == 0:
            return 0.0
        return abs(backtest_pnl - paper_pnl) / abs(backtest_pnl)

    def time_aligned_gap(self, backtest_trades: list, paper_trades: list) -> float:
        """
        Reality gap computed only for trades with matching timestamps.
        Mismatched timestamps are ignored (preserves determinism).
        """
        gap = 0.0
        for bt, pt in zip(backtest_trades, paper_trades):
            bt_ts = self._ts(bt)
            pt_ts = self._ts(pt)
            if bt_ts == pt_ts:
                bt_pnl = getattr(bt, "pnl", bt.get("pnl", 0.0) if isinstance(bt, dict) else 0.0)
                pt_pnl = getattr(pt, "pnl", pt.get("pnl", 0.0) if isinstance(pt, dict) else 0.0)
                gap += abs(bt_pnl - pt_pnl)
        return gap

    def avg_slippage_bps(self, validation_logs: list) -> float:
        if not validation_logs:
            return 0.0
        values = [
            float(getattr(v, "slippage_error_bps", 0) or v.get("slippage_error_bps", 0))
            for v in validation_logs
        ]
        return sum(values) / len(values)

    def win_rate(self, trades: list) -> float:
        if not trades:
            return 0.0
        wins = sum(
            1 for t in trades
            if (getattr(t, "pnl", None) or t.get("pnl", 0)) > 0
        )
        return wins / len(trades)

    def execution_efficiency(self, ideal_price: float, actual_price: float) -> float:
        if actual_price == 0:
            return 0.0
        return ideal_price / actual_price

    def session_count(self, trades: list) -> int:
        """Count distinct session_dates in the trade list."""
        dates = set()
        for t in trades:
            d = getattr(t, "session_date", None) or (
                t.get("session_date") if isinstance(t, dict) else None
            )
            if d:
                dates.add(str(d))
        return len(dates)
