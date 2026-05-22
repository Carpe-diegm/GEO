import asyncio
import random
import uuid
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


SESSION_COUNT = 250
RANDOM_SEED = 1801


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
            weights=[0.65, 0.15, 0.20],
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


def _bucket() -> dict:
    return {
        "slot_assignments": 0,
        "total_alpha": 0.0,
        "telecom_wins": 0,
        "it_wins": 0,
        "winner_alpha_sum": 0.0,
        "alpha_gap_sum": 0.0,
        "dual_eligible_count": 0,
    }


def _winner_context(t_eligible: bool, i_eligible: bool, t_alpha: float, i_alpha: float):
    if t_eligible and i_eligible:
        if t_alpha >= i_alpha:
            return "TELECOM", t_alpha, t_alpha - i_alpha, True
        return "IT", i_alpha, i_alpha - t_alpha, True

    if t_eligible:
        return "TELECOM", t_alpha, t_alpha, False

    if i_eligible:
        return "IT", i_alpha, i_alpha, False

    return None, 0.0, 0.0, False


def _record_assignment(bucket: dict, sector: str, winner_alpha: float, alpha_gap: float, dual_eligible: bool):
    bucket["slot_assignments"] += 1
    bucket["total_alpha"] += winner_alpha
    bucket["winner_alpha_sum"] += winner_alpha
    bucket["alpha_gap_sum"] += alpha_gap
    bucket["dual_eligible_count"] += int(dual_eligible)

    if sector == "TELECOM":
        bucket["telecom_wins"] += 1
    elif sector == "IT":
        bucket["it_wins"] += 1


async def run_regime_alpha_interaction_audit() -> None:
    random.seed(RANDOM_SEED)
    router = _make_router()
    by_regime = {
        "NORMAL": _bucket(),
        "VOLATILE": _bucket(),
    }
    stressed_blocked_expansions = 0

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

        winner, winner_alpha, alpha_gap, dual_eligible = _winner_context(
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

        if regime == "STRESSED" and sector in {"TELECOM", "IT"} and winner == sector:
            if result.get("status") == "SKIPPED" or not priority_info.selected:
                stressed_blocked_expansions += 1
            continue

        if regime not in by_regime:
            continue

        if (
            result.get("status") == "FILLED"
            and sector in {"TELECOM", "IT"}
            and priority_info.selected
            and winner == sector
        ):
            _record_assignment(
                by_regime[regime],
                sector=sector,
                winner_alpha=winner_alpha,
                alpha_gap=alpha_gap,
                dual_eligible=dual_eligible,
            )

    print("\n### Phase 18A Regime x Alpha Interaction Audit (250 Sessions)")
    for regime in ["NORMAL", "VOLATILE"]:
        bucket = by_regime[regime]
        assignments = bucket["slot_assignments"]
        alpha_per_slot = bucket["total_alpha"] / assignments if assignments else 0.0
        avg_winner_alpha = bucket["winner_alpha_sum"] / assignments if assignments else 0.0
        avg_alpha_gap = bucket["alpha_gap_sum"] / assignments if assignments else 0.0

        print(f"\n{regime}")
        print(f"slots: {assignments}")
        print(f"total alpha: {bucket['total_alpha']:.2f} bps")
        print(f"alpha/slot: {alpha_per_slot:.2f} bps")
        print(f"telecom wins: {bucket['telecom_wins']}")
        print(f"it wins: {bucket['it_wins']}")
        print(f"avg winner alpha: {avg_winner_alpha:.2f} bps")
        print(f"avg alpha gap: {avg_alpha_gap:.2f} bps")
        print(f"dual eligible count: {bucket['dual_eligible_count']}")

    normal = by_regime["NORMAL"]
    volatile = by_regime["VOLATILE"]
    normal_alpha_per_slot = (
        normal["total_alpha"] / normal["slot_assignments"]
        if normal["slot_assignments"]
        else 0.0
    )
    volatile_alpha_per_slot = (
        volatile["total_alpha"] / volatile["slot_assignments"]
        if volatile["slot_assignments"]
        else 0.0
    )
    normal_gap = (
        normal["alpha_gap_sum"] / normal["slot_assignments"]
        if normal["slot_assignments"]
        else 0.0
    )
    volatile_gap = (
        volatile["alpha_gap_sum"] / volatile["slot_assignments"]
        if volatile["slot_assignments"]
        else 0.0
    )

    alpha_drop = (
        (normal_alpha_per_slot - volatile_alpha_per_slot) / normal_alpha_per_slot
        if normal_alpha_per_slot
        else 0.0
    )
    gap_compressed = volatile_gap < normal_gap * 0.85 if normal_gap else False
    alpha_weaker = alpha_drop >= 0.15

    print("\nSTRESSED")
    print(f"blocked expansions: {stressed_blocked_expansions}")

    if alpha_weaker and gap_compressed:
        policy_read = "PROMOTE Phase 18B research: require larger alpha advantage in VOLATILE"
    else:
        policy_read = "Do not promote a VOLATILE alpha-gap live rule yet"

    print(f"\nPolicy read: {policy_read}.")


if __name__ == "__main__":
    asyncio.run(run_regime_alpha_interaction_audit())
