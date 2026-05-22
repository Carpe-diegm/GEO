import asyncio
import random
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock

from backend.app.adapters.zerodha.client import ZerodhaClient
from backend.app.core.decision.decision_scoring_engine import DecisionScoringEngine
from backend.app.core.decision.regime_classifier import RegimeClassifier
from backend.app.core.execution.adaptive_liquidity_controller import AdaptiveLiquidityController
from backend.app.core.execution.paper_broker import PaperBrokerAdapter
from backend.app.core.execution.router import ExecutionRouter, SystemMode
from backend.app.core.execution.validator import PreTradeValidator
from backend.app.core.portfolio.capacity_prioritizer import CapacityPrioritizer
from backend.app.core.portfolio.sector_capacity_calibrator import SectorCapacityCalibrator
from backend.app.core.portfolio.telecom_expand_observer import TelecomExpandObserver
from backend.app.core.safety.rollback_monitor import RollbackMonitor
from backend.app.core.utils.market_phase import MarketPhase


SESSION_COUNT = 500
RANDOM_SEED = 1902
RECENCY_WINDOW = 20
CONCENTRATION_THRESHOLD = 0.60


@dataclass
class Intent:
    intent_id: uuid.UUID
    symbol: str
    sector: str
    qty: int
    action: str
    decision_price: float
    client_order_id: uuid.UUID = field(default_factory=uuid.uuid4)


def _make_router() -> ExecutionRouter:
    validator = MagicMock(spec=PreTradeValidator)
    validator.validate_intent.return_value = {"valid": True, "reason_codes": []}

    paper_broker = AsyncMock(spec=PaperBrokerAdapter)
    paper_broker.place_order.return_value = {
        "fill_price": 100.0,
        "simulated_slippage_bps": 10.0,
    }

    rollback_monitor = MagicMock(spec=RollbackMonitor)
    rollback_monitor.is_global_fallback = False

    adaptive_controller = MagicMock(spec=AdaptiveLiquidityController)
    adaptive_controller.multipliers = {}
    adaptive_controller.process_fill_history.return_value = {}

    decision_score = MagicMock()
    decision_score.action = "LIVE"
    decision_score.total_score = 8.5
    decision_score.reason_codes = []

    decision_engine = MagicMock(spec=DecisionScoringEngine)
    decision_engine.evaluate.return_value = decision_score

    regime_classifier = MagicMock(spec=RegimeClassifier)
    regime_classifier.detect_regime.return_value = "NORMAL"

    return ExecutionRouter(
        validator,
        paper_broker,
        MagicMock(spec=ZerodhaClient),
        rollback_monitor,
        adaptive_controller,
        decision_engine,
        regime_classifier,
        MagicMock(spec=CapacityPrioritizer),
        MagicMock(spec=SectorCapacityCalibrator),
        MagicMock(spec=TelecomExpandObserver),
    )


def _phase_for_regime(regime: str) -> MarketPhase:
    if regime == "STRESSED":
        return random.choices(
            [MarketPhase.NORMAL, MarketPhase.MIDDAY, MarketPhase.CLOSE],
            weights=[0.60, 0.15, 0.25],
        )[0]
    return random.choices(
        [MarketPhase.NORMAL, MarketPhase.MIDDAY, MarketPhase.CLOSE],
        weights=[0.82, 0.12, 0.06],
    )[0]


def _alpha_range(regime: str, sector: str) -> tuple[float, float]:
    if regime == "VOLATILE":
        return (1.5, 7.5) if sector == "TELECOM" else (2.0, 8.0)
    if regime == "STRESSED":
        return (0.5, 4.0) if sector == "TELECOM" else (0.5, 4.5)
    return (2.0, 8.0) if sector == "TELECOM" else (3.0, 9.0)


def _eligible_probability(regime: str, sector: str) -> float:
    if regime == "VOLATILE":
        return 0.46 if sector == "TELECOM" else 0.40
    if regime == "STRESSED":
        return 0.35 if sector == "TELECOM" else 0.30
    return 0.58 if sector == "TELECOM" else 0.44


def _banking_active_count(regime: str) -> int:
    if regime == "NORMAL":
        return random.choices([0, 1, 2, 3], weights=[0.45, 0.35, 0.15, 0.05])[0]
    return random.choices([0, 1, 2, 3], weights=[0.25, 0.35, 0.25, 0.15])[0]


def _banking_slippage(regime: str, active_count: int) -> float:
    regime_penalty = 0.0 if regime == "NORMAL" else 0.55 if regime == "VOLATILE" else 0.95
    congestion_penalty = max(active_count - 1, 0) * 0.35
    return 10.9 + regime_penalty + congestion_penalty + random.uniform(0.0, 1.4)


def _winner_context(t_eligible: bool, i_eligible: bool, t_alpha: float, i_alpha: float):
    if t_eligible and i_eligible:
        if t_alpha >= i_alpha:
            return "TELECOM", t_alpha, t_alpha - i_alpha
        return "IT", i_alpha, i_alpha - t_alpha

    if t_eligible:
        return "TELECOM", t_alpha, t_alpha

    if i_eligible:
        return "IT", i_alpha, i_alpha

    return None, 0.0, 0.0


def _bucket() -> dict:
    return {
        "slot_count": 0,
        "total_alpha": 0.0,
        "telecom_wins": 0,
        "it_wins": 0,
        "winner_alpha_sum": 0.0,
        "alpha_gap_sum": 0.0,
    }


def _recency_state(recency_window: deque, winning_sector: str) -> str:
    if not recency_window:
        return "BALANCED"

    winning_sector_share = recency_window.count(winning_sector) / len(recency_window)
    if winning_sector_share >= CONCENTRATION_THRESHOLD:
        return "CONCENTRATED"
    return "BALANCED"


def _record_assignment(bucket: dict, sector: str, winner_alpha: float, alpha_gap: float):
    bucket["slot_count"] += 1
    bucket["total_alpha"] += winner_alpha
    bucket["winner_alpha_sum"] += winner_alpha
    bucket["alpha_gap_sum"] += alpha_gap

    if sector == "TELECOM":
        bucket["telecom_wins"] += 1
    elif sector == "IT":
        bucket["it_wins"] += 1


def _alpha_per_slot(bucket: dict) -> float:
    return bucket["total_alpha"] / bucket["slot_count"] if bucket["slot_count"] else 0.0


def _degradation(balanced: dict, concentrated: dict) -> float:
    balanced_alpha = _alpha_per_slot(balanced)
    concentrated_alpha = _alpha_per_slot(concentrated)
    if not balanced_alpha or not concentrated["slot_count"]:
        return 0.0
    return (balanced_alpha - concentrated_alpha) / balanced_alpha


async def run_recency_regime_control_audit() -> None:
    random.seed(RANDOM_SEED)
    router = _make_router()
    expansion_recency = deque(maxlen=RECENCY_WINDOW)
    by_regime_and_state = {
        regime: {"BALANCED": _bucket(), "CONCENTRATED": _bucket()}
        for regime in ["NORMAL", "VOLATILE"]
    }
    stressed_blocked = 0
    stressed_violations = 0

    import backend.app.core.execution.router as router_module

    for i in range(SESSION_COUNT):
        regime = random.choices(
            ["NORMAL", "VOLATILE", "STRESSED"],
            weights=[0.66, 0.24, 0.10],
        )[0]
        phase = _phase_for_regime(regime)
        sector = random.choices(
            ["BANKING", "TELECOM", "IT"],
            weights=[0.38, 0.31, 0.31],
        )[0]
        intent = Intent(uuid.uuid4(), f"SYM{i}", sector, 100, "BUY", 1000.0)

        t_eligible = random.random() < _eligible_probability(regime, "TELECOM")
        i_eligible = random.random() < _eligible_probability(regime, "IT")
        t_low, t_high = _alpha_range(regime, "TELECOM")
        i_low, i_high = _alpha_range(regime, "IT")
        t_alpha = random.uniform(t_low, t_high) if t_eligible else 0.0
        i_alpha = random.uniform(i_low, i_high) if i_eligible else 0.0
        winner, winner_alpha, alpha_gap = _winner_context(
            t_eligible, i_eligible, t_alpha, i_alpha
        )

        banking_active_count = _banking_active_count(regime)
        recent_executions = [{"sector": "BANKING"} for _ in range(banking_active_count)]
        live_slippage = (
            _banking_slippage(regime, banking_active_count)
            if sector == "BANKING"
            else 11.5 + random.uniform(0.0, 1.8)
        )

        router_module.get_market_phase = MagicMock(return_value=phase)
        router_module.is_telecom_expand_window_open = MagicMock(
            return_value=phase != MarketPhase.CLOSE
        )
        router.regime_observer.classify = MagicMock(
            return_value={
                "instant_state": regime,
                "smoothed_state": regime,
                "vol_bucket": 1.0 if regime == "NORMAL" else 2.0,
            }
        )
        router.capacity_calibrator.evaluate = MagicMock(
            return_value={"effective_live_cap": 3 if regime == "NORMAL" else 2}
        )

        def telecom_shadow(*, sector, **_kwargs):
            return {
                "telecom_shadow_expand": t_eligible if sector == "TELECOM" else False,
                "telecom_shadow_expand_alpha_bps": t_alpha if sector == "TELECOM" else None,
            }

        router.telecom_observer.evaluate_shadow_expand = MagicMock(side_effect=telecom_shadow)
        router.it_expand_observer.evaluate = MagicMock(
            return_value={
                "it_shadow_expand": i_eligible,
                "it_shadow_alpha_bps": i_alpha,
            }
        )
        router.live_broker.place_order = MagicMock(
            return_value={
                "fill_price": 100.0,
                "filled_qty": 10,
                "latency_ms": 10,
                "actual_slippage_bps": live_slippage,
            }
        )

        priority_info = MagicMock()
        priority_info.selected = sector == "BANKING"
        router.prioritizer.prioritize.return_value = [priority_info]

        result = await router.execute(
            intent,
            {"recent_prices": [100.0] * 10},
            SystemMode.LIVE_TRADING,
            {},
            recent_executions,
        )

        if sector in {"TELECOM", "IT"} and winner == sector and regime == "STRESSED":
            if result.get("status") == "FILLED" and priority_info.selected:
                stressed_violations += 1
            else:
                stressed_blocked += 1
            continue

        if (
            result.get("status") == "FILLED"
            and sector in {"TELECOM", "IT"}
            and priority_info.selected
            and winner == sector
            and regime in by_regime_and_state
        ):
            recency_state = _recency_state(expansion_recency, sector)
            _record_assignment(
                by_regime_and_state[regime][recency_state],
                sector=sector,
                winner_alpha=winner_alpha,
                alpha_gap=alpha_gap,
            )
            expansion_recency.append(sector)

    print("\n### Phase 19C Recency x Regime Control Audit (500 Sessions)")
    print("| Regime   | Recency State | Slots | Total Alpha | Alpha/Slot | Telecom | IT | Avg Winner | Avg Gap |")
    print("| -------- | ------------- | ----- | ----------- | ---------- | ------- | -- | ---------- | ------- |")

    for regime in ["NORMAL", "VOLATILE"]:
        for state in ["BALANCED", "CONCENTRATED"]:
            bucket = by_regime_and_state[regime][state]
            avg_winner_alpha = (
                bucket["winner_alpha_sum"] / bucket["slot_count"] if bucket["slot_count"] else 0.0
            )
            avg_alpha_gap = (
                bucket["alpha_gap_sum"] / bucket["slot_count"] if bucket["slot_count"] else 0.0
            )
            print(
                f"| {regime:<8} | {state:<13} | {bucket['slot_count']:<5} | "
                f"{bucket['total_alpha']:<11.2f} | {_alpha_per_slot(bucket):<10.2f} | "
                f"{bucket['telecom_wins']:<7} | {bucket['it_wins']:<2} | "
                f"{avg_winner_alpha:<10.2f} | {avg_alpha_gap:<7.2f} |"
            )

    print("\n| Regime   | Concentrated Degradation |")
    print("| -------- | ------------------------ |")
    degradation_by_regime = {}
    for regime in ["NORMAL", "VOLATILE"]:
        balanced = by_regime_and_state[regime]["BALANCED"]
        concentrated = by_regime_and_state[regime]["CONCENTRATED"]
        degradation_by_regime[regime] = _degradation(balanced, concentrated)
        print(f"| {regime:<8} | {degradation_by_regime[regime] * 100:<24.1f}% |")

    controlled_signal = [
        regime
        for regime, degradation in degradation_by_regime.items()
        if by_regime_and_state[regime]["CONCENTRATED"]["slot_count"] >= 10
        and degradation > 0.08
    ]

    print("\nSTRESSED")
    print(f"blocked expansions: {stressed_blocked}")
    print(f"violations: {stressed_violations}")

    if len(controlled_signal) == 2:
        policy_read = "Concentration remains harmful after regime control"
    elif controlled_signal:
        policy_read = f"Concentration signal is regime-specific: {', '.join(controlled_signal)}"
    else:
        policy_read = "Concentration effect does not survive regime control"

    print(f"\nPolicy read: {policy_read}.")


if __name__ == "__main__":
    asyncio.run(run_recency_regime_control_audit())
