"""
Phase 5.6 — Paper Trading Test Suite
Covers: drift escalation, promotion gate, rolling metrics, paper broker, router mode guard.
"""
import pytest
import asyncio
from datetime import datetime, date, timezone, timedelta
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

from backend.app.core.validation.live_validator   import LiveValidator
from backend.app.core.validation.metrics          import RollingMetrics
from backend.app.core.validation.promotion_gate   import PromotionGate
from backend.app.core.execution.paper_broker      import PaperBrokerAdapter
from backend.app.core.execution.router            import ExecutionRouter, SystemMode


# ─── helpers ───────────────────────────────────────────────────────────────

@dataclass
class Trade:
    pnl: float
    session_date: date
    created_at: datetime

@dataclass
class Intent:
    action: str
    qty: int
    decision_price: float
    client_order_id: str = "mock-id"
    symbol: str = "TCS"


# ─── 1. Live Validator — 4-tier drift escalation ───────────────────────────

class TestLiveValidator:
    v = LiveValidator()

    def test_normal_no_drift(self):
        r = self.v.evaluate_drift(100.0, 100.1)   # 0.10 %
        assert r["tier"] == "NORMAL"
        assert r["action"] == "NONE"

    def test_tier2_confidence_penalty(self):
        r = self.v.evaluate_drift(100.0, 100.25)  # 0.25 %
        assert r["tier"] == "CONFIDENCE_PENALTY"
        assert r["confidence_penalty"] == pytest.approx(0.20)

    def test_tier3_reduce_size(self):
        r = self.v.evaluate_drift(100.0, 100.40)  # 0.40 %
        assert r["tier"] == "REDUCE_SIZE"
        assert r["size_multiplier"] == pytest.approx(0.50)

    def test_tier4_hard_freeze(self):
        r = self.v.evaluate_drift(100.0, 101.0)   # 1.00 %
        assert r["tier"] == "HARD_FREEZE"
        assert r["action"] == "FREEZE_SYMBOL"

    def test_validate_execution_returns_valid_false_on_freeze(self):
        decision = {"price": 100.0}
        fill     = {"fill_price": 101.0}
        result   = self.v.validate_execution(decision, fill)
        assert result["valid"] is False
        assert result["reason"] == "SYMBOL_BLOCKED"


# ─── 2. Rolling Metrics ─────────────────────────────────────────────────────

class TestRollingMetrics:
    m = RollingMetrics()

    def _trade(self, pnl, days_ago=0, session_delta=0):
        return Trade(
            pnl=pnl,
            session_date=date.today() - timedelta(days=session_delta),
            created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        )

    def test_last_n_trades_slices_correctly(self):
        trades = [self._trade(i) for i in range(100)]
        assert len(self.m.last_n_trades(trades, 50)) == 50

    def test_last_1_day_filters(self):
        trades = [
            self._trade(1, days_ago=0),
            self._trade(2, days_ago=2),
        ]
        assert len(self.m.last_1_day(trades)) == 1

    def test_session_count_distinct(self):
        trades = [
            self._trade(1, session_delta=0),
            self._trade(2, session_delta=0),   # same session
            self._trade(3, session_delta=1),
        ]
        assert self.m.session_count(trades) == 2

    def test_reality_gap_normalised(self):
        assert self.m.reality_gap(100.0, 85.0) == pytest.approx(0.15)

    def test_reality_gap_zero_backtest(self):
        assert self.m.reality_gap(0.0, 50.0) == 0.0


# ─── 3. Promotion Gate ──────────────────────────────────────────────────────

class TestPromotionGate:
    gate = PromotionGate()

    def _window(self, trade_count=50, session_count=5, reality_gap=0.05, slippage=10.0):
        return {
            "reality_gap":       reality_gap,
            "avg_slippage_bps":  slippage,
            "trade_count":       trade_count,
            "session_count":     session_count,
        }

    def test_eligible_when_all_windows_pass(self):
        result = self.gate.evaluate(
            last_50=self._window(), last_1_day=self._window(), last_5_sessions=self._window()
        )
        assert result["eligible_for_live"] is True
        assert result["requires_manual_approval"] is False
        assert result["reasons"] == []

    def test_insufficient_trade_count(self):
        result = self.gate.evaluate(
            last_50=self._window(trade_count=31),
            last_1_day=self._window(),
            last_5_sessions=self._window(trade_count=31, session_count=3),
        )
        assert result["eligible_for_live"] is False
        assert result["requires_manual_approval"] is True
        assert "INSUFFICIENT_TRADE_COUNT" in result["reasons"]

    def test_reality_gap_exceeded(self):
        result = self.gate.evaluate(
            last_50=self._window(reality_gap=0.20),
            last_1_day=self._window(),
            last_5_sessions=self._window(),
        )
        assert result["eligible_for_live"] is False
        assert "REALITY_GAP_EXCEEDED" in result["reasons"]

    def test_zombie_orders_block_all_windows(self):
        result = self.gate.evaluate(
            last_50=self._window(), last_1_day=self._window(), last_5_sessions=self._window(),
            zombie_orders=1,
        )
        assert result["eligible_for_live"] is False
        assert "ZOMBIE_ORDERS_PRESENT" in result["reasons"]

    def test_single_window_passing_is_insufficient(self):
        """Strategy must pass ALL three windows simultaneously."""
        result = self.gate.evaluate(
            last_50=self._window(),
            last_1_day=self._window(trade_count=5),  # fails min trade count
            last_5_sessions=self._window(),
        )
        assert result["eligible_for_live"] is False


# ─── 4. Paper Broker ────────────────────────────────────────────────────────

class TestPaperBrokerAdapter:

    @pytest.mark.asyncio
    async def test_buy_fill_price_above_ask(self):
        broker   = PaperBrokerAdapter(base_latency_ms=100)
        intent   = Intent(action="BUY", qty=100, decision_price=3850.0)
        snapshot = {"bid": 3849.0, "ask": 3851.0}
        fill     = await broker.place_order(intent, snapshot)
        assert fill["fill_price"] > snapshot["ask"]
        assert fill["status"] == "FILLED"
        assert fill["simulated_slippage_bps"] > 0

    @pytest.mark.asyncio
    async def test_sell_fill_price_below_bid(self):
        broker   = PaperBrokerAdapter(base_latency_ms=100)
        intent   = Intent(action="SELL", qty=100, decision_price=3850.0)
        snapshot = {"bid": 3849.0, "ask": 3851.0}
        fill     = await broker.place_order(intent, snapshot)
        assert fill["fill_price"] < snapshot["bid"]


# ─── 5. Execution Router — mode guard ───────────────────────────────────────

class TestExecutionRouter:

    def _build_router(self, mode):
        validator    = MagicMock()
        validator.validate_intent.return_value = {"valid": True, "reason_codes": []}
        paper_broker = AsyncMock()
        paper_broker.place_order.return_value = {"status": "FILLED", "fill_price": 100.0}
        live_broker  = MagicMock()
        return ExecutionRouter(validator, paper_broker, live_broker), paper_broker, live_broker

    @pytest.mark.asyncio
    async def test_paper_mode_calls_paper_broker(self):
        router, paper, live = self._build_router(SystemMode.PAPER_TRADING)
        intent   = Intent(action="BUY", qty=10, decision_price=100.0)
        snapshot = {"bid": 99.5, "ask": 100.5}
        await router.execute(intent, snapshot, SystemMode.PAPER_TRADING, {}, [])
        paper.place_order.assert_called_once()
        live.place_order.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_mode_returns_skipped(self):
        router, _, _ = self._build_router(None)
        intent   = Intent(action="BUY", qty=10, decision_price=100.0)
        snapshot = {"bid": 99.5, "ask": 100.5}
        result   = await router.execute(intent, snapshot, SystemMode.SHADOW, {}, [])
        assert result["status"] == "SKIPPED"


# ─── 6. Mandatory Promotion Gate Tests (4 required) ─────────────────────────

class TestPromotionGateMandatory:
    """
    These four cases MUST remain green before any live promotion is considered.
    """
    gate = PromotionGate()

    def _good_window(self):
        return {
            "reality_gap":      0.05,
            "avg_slippage_bps": 10.0,
            "trade_count":      50,
            "session_count":    5,
        }

    # ── 1. Duplicate intent_id ──────────────────────────────────────────────
    def test_duplicate_intent_id_rejected_at_db_level(self):
        """
        Duplicate intent_id uniqueness is enforced by DB UNIQUE(intent_id).
        This test verifies the promotion gate is not misled by duplicates
        inflating trade_count — session_count must remain the true gate.
        """
        # Simulate 50 trades but only 1 distinct session (could happen if
        # duplicates leak through before DB constraint fires)
        window_with_dup_sessions = {
            "reality_gap":      0.05,
            "avg_slippage_bps": 10.0,
            "trade_count":      50,
            "session_count":    1,   # 1 session despite 50 trades → gate must block
        }
        result = self.gate.evaluate(
            last_50=window_with_dup_sessions,
            last_1_day=self._good_window(),
            last_5_sessions=window_with_dup_sessions,
        )
        assert result["eligible_for_live"] is False
        assert "INSUFFICIENT_SESSION_COUNT" in result["reasons"]
        assert result["promotion_status"] == "PENDING_SAMPLE"

    # ── 2. Fewer than 5 sessions blocks promotion even if 50 trades exist ──
    def test_fewer_than_5_sessions_blocks_despite_50_trades(self):
        window_4_sessions = {
            "reality_gap":      0.05,
            "avg_slippage_bps": 10.0,
            "trade_count":      50,    # meets trade minimum
            "session_count":    4,     # one session short
        }
        result = self.gate.evaluate(
            last_50=window_4_sessions,
            last_1_day=self._good_window(),
            last_5_sessions=window_4_sessions,
        )
        assert result["eligible_for_live"] is False
        assert result["promotion_status"] == "PENDING_SAMPLE"
        assert "INSUFFICIENT_SESSION_COUNT" in result["reasons"]
        # trade count is fine — must not appear in reasons
        assert "INSUFFICIENT_TRADE_COUNT" not in result["reasons"]

    # ── 3. One failed window rejects promotion even if two pass ─────────────
    def test_one_failed_window_rejects_even_if_two_pass(self):
        failing_window = {
            "reality_gap":      0.20,  # exceeds 15 % limit
            "avg_slippage_bps": 10.0,
            "trade_count":      50,
            "session_count":    5,
        }
        result = self.gate.evaluate(
            last_50=self._good_window(),       # ✅ pass
            last_1_day=self._good_window(),    # ✅ pass
            last_5_sessions=failing_window,    # ❌ fail
        )
        assert result["eligible_for_live"] is False
        assert result["promotion_status"] == "REJECTED_MANUAL_REVIEW"
        assert result["requires_manual_approval"] is True
        assert "REALITY_GAP_EXCEEDED" in result["reasons"]
        # windows detail must reflect individual states
        assert result["windows"]["last_50_trades"]["eligible"] is True
        assert result["windows"]["last_1_day"]["eligible"] is True
        assert result["windows"]["last_5_sessions"]["eligible"] is False

    # ── 4. Unresolved blocking anomaly forces manual review ─────────────────
    def test_unresolved_blocking_anomaly_forces_manual_review(self):
        """
        Even a fully passing metric window must be rejected if there is
        at least one unresolved blocking anomaly (e.g. a zombie order).
        Non-blocking anomalies must NOT trigger this.
        """
        result_blocking = self.gate.evaluate(
            last_50=self._good_window(),
            last_1_day=self._good_window(),
            last_5_sessions=self._good_window(),
            unresolved_blocking_anomalies=1,   # e.g. zombie order unresolved
        )
        assert result_blocking["eligible_for_live"] is False
        assert result_blocking["promotion_status"] == "REJECTED_MANUAL_REVIEW"
        assert result_blocking["requires_manual_approval"] is True
        assert "UNRESOLVED_BLOCKING_ANOMALIES" in result_blocking["reasons"]

        # sanity: zero blocking anomalies → eligible
        result_clean = self.gate.evaluate(
            last_50=self._good_window(),
            last_1_day=self._good_window(),
            last_5_sessions=self._good_window(),
            unresolved_blocking_anomalies=0,
        )
        assert result_clean["eligible_for_live"] is True
        assert result_clean["promotion_status"] == "ELIGIBLE"
