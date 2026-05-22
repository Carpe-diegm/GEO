import asyncio
import random
import uuid
from collections import defaultdict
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


SESSION_COUNT = 150
RANDOM_SEED = 1703
FILL_HEALTH_STATES = ["HEALTHY", "SOFT", "DEGRADED"]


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


def _expansion_slippage(regime: str) -> float:
    if regime == "VOLATILE":
        return random.uniform(12.2, 14.4)
    if regime == "STRESSED":
        return random.uniform(13.0, 15.2)
    return random.uniform(11.2, 13.0)


def _stress_tape_slippage(index: int, regime: str, sector: str, banking_active_count: int) -> float:
    if sector == "BANKING":
        return _banking_slippage(regime, banking_active_count)

    if index < 45:
        return random.uniform(11.1, 12.3)
    if index < 90:
        return random.uniform(12.5, 13.1)
    return random.uniform(13.2, 15.0)


def _bucket() -> dict:
    return {
        "slot_assignments": 0,
        "expansion_alpha": 0.0,
        "telecom_alpha": 0.0,
        "it_alpha": 0.0,
        "regimes": {"NORMAL": 0, "VOLATILE": 0, "STRESSED": 0},
    }


def _fill_health_state(router: ExecutionRouter) -> str:
    if not router._recent_fill_slippage_bps:
        return "UNKNOWN"

    mean = sum(router._recent_fill_slippage_bps) / len(router._recent_fill_slippage_bps)
    if mean <= 12.4:
        return "HEALTHY"
    if mean <= 12.9:
        return "SOFT"
    return "DEGRADED"


async def _run_window(label: str, stress_tape: bool) -> dict:
    random.seed(RANDOM_SEED)
    router = _make_router()
    by_health = defaultdict(_bucket)

    import backend.app.core.execution.router as router_module

    for i in range(SESSION_COUNT):
        regime = random.choices(
            ["NORMAL", "VOLATILE", "STRESSED"],
            weights=[0.64, 0.27, 0.09],
        )[0]
        phase = _phase_for_regime(regime)
        sector = random.choices(
            ["BANKING", "TELECOM", "IT"],
            weights=[0.34, 0.33, 0.33],
        )[0]
        intent = Intent(uuid.uuid4(), f"SYM{i}", sector, 100, "BUY", 1000.0)

        t_eligible = random.random() < _eligible_probability(regime, "TELECOM")
        i_eligible = random.random() < _eligible_probability(regime, "IT")
        t_low, t_high = _alpha_range(regime, "TELECOM")
        i_low, i_high = _alpha_range(regime, "IT")
        t_alpha = random.uniform(t_low, t_high) if t_eligible else 0.0
        i_alpha = random.uniform(i_low, i_high) if i_eligible else 0.0

        banking_active_count = _banking_active_count(regime)
        recent_executions = [{"sector": "BANKING"} for _ in range(banking_active_count)]
        if stress_tape:
            live_slippage = _stress_tape_slippage(i, regime, sector, banking_active_count)
        else:
            live_slippage = (
                _banking_slippage(regime, banking_active_count)
                if sector == "BANKING"
                else _expansion_slippage(regime)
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

        if result.get("status") != "FILLED":
            continue

        if sector in {"TELECOM", "IT"} and priority_info.selected:
            realized_alpha = t_alpha if sector == "TELECOM" else i_alpha
            health_state = _fill_health_state(router)
            bucket = by_health[health_state]
            bucket["slot_assignments"] += 1
            bucket["expansion_alpha"] += realized_alpha
            bucket["regimes"][regime] += 1
            if sector == "TELECOM":
                bucket["telecom_alpha"] += realized_alpha
            else:
                bucket["it_alpha"] += realized_alpha

    return {"label": label, "by_health": by_health}


def _print_window(result: dict) -> None:
    by_health = result["by_health"]
    print(f"\n### {result['label']}")
    print("| Fill Health | Slots | Total Alpha | Alpha/Slot | Telecom A | IT A | NORMAL | VOLATILE | STRESSED |")
    print("| ----------- | ----- | ----------- | ---------- | --------- | ---- | ------ | -------- | -------- |")

    for health_state in FILL_HEALTH_STATES:
        bucket = by_health[health_state]
        alpha_per_slot = (
            bucket["expansion_alpha"] / bucket["slot_assignments"]
            if bucket["slot_assignments"]
            else 0.0
        )
        print(
            f"| {health_state:<11} | {bucket['slot_assignments']:<5} | "
            f"{bucket['expansion_alpha']:<11.2f} | {alpha_per_slot:<10.2f} | "
            f"{bucket['telecom_alpha']:<9.2f} | {bucket['it_alpha']:<4.2f} | "
            f"{bucket['regimes']['NORMAL']:<6} | {bucket['regimes']['VOLATILE']:<8} | "
            f"{bucket['regimes']['STRESSED']:<8} |"
        )

    healthy_alpha = (
        by_health["HEALTHY"]["expansion_alpha"] / by_health["HEALTHY"]["slot_assignments"]
        if by_health["HEALTHY"]["slot_assignments"]
        else 0.0
    )
    degraded_alpha = (
        by_health["DEGRADED"]["expansion_alpha"] / by_health["DEGRADED"]["slot_assignments"]
        if by_health["DEGRADED"]["slot_assignments"]
        else 0.0
    )

    if by_health["DEGRADED"]["slot_assignments"] == 0:
        policy_read = "INSUFFICIENT DEGRADED SAMPLE"
    elif degraded_alpha < healthy_alpha - 1.0:
        policy_read = "DEGRADED fill-health materially weakens expansion alpha"
    else:
        policy_read = "No material DEGRADED alpha decay in this window"

    print(f"\nPolicy read: {policy_read}.")


async def run_fill_health_attribution_audit() -> None:
    normal_window = await _run_window(
        "Phase 17C Fill-Health Attribution Audit - Baseline Tape (150 Sessions)",
        stress_tape=False,
    )
    stress_window = await _run_window(
        "Phase 17C Fill-Health Attribution Audit - Stress Tape (150 Sessions)",
        stress_tape=True,
    )

    _print_window(normal_window)
    _print_window(stress_window)


if __name__ == "__main__":
    asyncio.run(run_fill_health_attribution_audit())
