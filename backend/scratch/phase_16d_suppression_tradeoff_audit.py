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


SUPPRESSION_THRESHOLD_BPS = 0.5
SESSION_COUNT = 100
RANDOM_SEED = 1604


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


def _scenario() -> tuple[str, bool, bool, float, float]:
    scenario = random.choices(
        ["LOW_GAP", "MEDIUM_GAP", "HIGH_GAP", "SINGLE"],
        weights=[0.35, 0.20, 0.25, 0.20],
    )[0]

    if scenario == "LOW_GAP":
        t_alpha = random.uniform(2.0, 4.0)
        i_alpha = max(0.0, t_alpha + random.uniform(-0.45, 0.45))
        return scenario, True, True, t_alpha, i_alpha

    if scenario == "MEDIUM_GAP":
        t_alpha = random.uniform(2.0, 5.0)
        i_alpha = t_alpha + random.choice(
            [random.uniform(0.55, 1.5), random.uniform(-1.5, -0.55)]
        )
        return scenario, True, True, t_alpha, max(0.0, i_alpha)

    if scenario == "HIGH_GAP":
        t_alpha = random.uniform(2.0, 5.0)
        i_alpha = t_alpha + random.choice(
            [random.uniform(1.6, 3.5), random.uniform(-3.5, -1.6)]
        )
        return scenario, True, True, t_alpha, max(0.0, i_alpha)

    t_eligible = random.random() < 0.5
    i_eligible = not t_eligible
    t_alpha = random.uniform(2.0, 6.0) if t_eligible else 0.0
    i_alpha = random.uniform(2.0, 6.0) if i_eligible else 0.0
    return scenario, t_eligible, i_eligible, t_alpha, i_alpha


def _slippage_cost(regime: str) -> float:
    if regime == "VOLATILE":
        return random.uniform(1.4, 2.8)
    return random.uniform(0.7, 1.6)


def _bucket() -> dict:
    return {
        "sessions": 0,
        "contentions": 0,
        "suppressions": 0,
        "assignments": 0,
        "counterfactual_assignments": 0,
        "captured_alpha": 0.0,
        "counterfactual_alpha": 0.0,
        "forgone_alpha": 0.0,
        "slippage_saved": 0.0,
        "net_tradeoff": 0.0,
    }


async def run_suppression_tradeoff_audit() -> None:
    random.seed(RANDOM_SEED)
    router = _make_router()
    results = []

    import backend.app.core.execution.router as router_module

    for i in range(SESSION_COUNT):
        intent_sector = random.choice(["TELECOM", "IT"])
        intent = Intent(uuid.uuid4(), f"SYM{i}", intent_sector, 100, "BUY", 1000.0)
        regime = random.choices(["NORMAL", "VOLATILE"], weights=[0.72, 0.28])[0]
        scenario, t_eligible, i_eligible, t_alpha, i_alpha = _scenario()
        slot_slippage_cost = _slippage_cost(regime)

        router_module.get_market_phase = MagicMock(return_value=MarketPhase.NORMAL)
        router_module.is_telecom_expand_window_open = MagicMock(return_value=True)
        router.regime_observer.classify = MagicMock(
            return_value={
                "instant_state": regime,
                "smoothed_state": regime,
                "vol_bucket": 1.0,
            }
        )
        router.capacity_calibrator.evaluate = MagicMock(return_value={"effective_live_cap": 3})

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
                "actual_slippage_bps": 11.5 + slot_slippage_cost,
            }
        )

        priority_info = MagicMock()
        priority_info.selected = False
        router.prioritizer.prioritize.return_value = [priority_info]

        await router.execute(
            intent,
            {"recent_prices": [100.0] * 10},
            SystemMode.LIVE_TRADING,
            {},
            [],
        )

        both_eligible = t_eligible and i_eligible
        winner = None
        winner_alpha = 0.0
        runner_up_alpha = 0.0
        if both_eligible:
            if t_alpha >= i_alpha:
                winner, winner_alpha, runner_up_alpha = "TELECOM", t_alpha, i_alpha
            else:
                winner, winner_alpha, runner_up_alpha = "IT", i_alpha, t_alpha
        elif t_eligible:
            winner, winner_alpha = "TELECOM", t_alpha
        elif i_eligible:
            winner, winner_alpha = "IT", i_alpha

        alpha_gap = abs(winner_alpha - runner_up_alpha) if both_eligible else None
        suppressed = bool(both_eligible and alpha_gap < SUPPRESSION_THRESHOLD_BPS)
        counterfactual_expanded = bool(winner and intent_sector == winner)
        expanded = priority_info.selected
        captured_alpha = winner_alpha if expanded else 0.0
        counterfactual_alpha = winner_alpha if counterfactual_expanded else 0.0
        forgone_alpha = winner_alpha if suppressed and counterfactual_expanded else 0.0
        slippage_saved = slot_slippage_cost if suppressed and counterfactual_expanded else 0.0

        results.append(
            {
                "regime": regime,
                "scenario": scenario,
                "both_eligible": both_eligible,
                "suppressed": suppressed,
                "expanded": expanded,
                "counterfactual_expanded": counterfactual_expanded,
                "captured_alpha": captured_alpha,
                "counterfactual_alpha": counterfactual_alpha,
                "forgone_alpha": forgone_alpha,
                "slippage_saved": slippage_saved,
            }
        )

    by_regime = defaultdict(_bucket)
    total = _bucket()
    for row in results:
        for bucket in (total, by_regime[row["regime"]]):
            bucket["sessions"] += 1
            bucket["contentions"] += int(row["both_eligible"])
            bucket["suppressions"] += int(row["suppressed"])
            bucket["assignments"] += int(row["expanded"])
            bucket["counterfactual_assignments"] += int(row["counterfactual_expanded"])
            bucket["captured_alpha"] += row["captured_alpha"]
            bucket["counterfactual_alpha"] += row["counterfactual_alpha"]
            bucket["forgone_alpha"] += row["forgone_alpha"]
            bucket["slippage_saved"] += row["slippage_saved"]
            bucket["net_tradeoff"] += row["slippage_saved"] - row["forgone_alpha"]

    alpha_per_slot = total["captured_alpha"] / total["assignments"] if total["assignments"] else 0.0
    counterfactual_alpha_per_slot = (
        total["counterfactual_alpha"] / total["counterfactual_assignments"]
        if total["counterfactual_assignments"]
        else 0.0
    )

    print("\n### Phase 16D Suppression Tradeoff Audit (100 Sessions)")
    print(f"| Metric                                | Value                       |")
    print(f"| ------------------------------------- | --------------------------- |")
    print(f"| Total Slot Contention Events          | {total['contentions']:<27} |")
    print(f"| Low-Confidence Suppressions           | {total['suppressions']:<27} |")
    print(f"| Actual Slot Assignments               | {total['assignments']:<27} |")
    print(f"| No-Suppression Assignments            | {total['counterfactual_assignments']:<27} |")
    print(f"| Total Alpha Captured                  | {total['captured_alpha']:<27.2f} bps |")
    print(f"| Alpha/Slot                            | {alpha_per_slot:<27.2f} bps/slot |")
    print(f"| No-Suppression Alpha/Slot             | {counterfactual_alpha_per_slot:<27.2f} bps/slot |")
    print(f"| Alpha Forgone By Suppression          | {total['forgone_alpha']:<27.2f} bps |")
    print(f"| Slippage Budget Saved                 | {total['slippage_saved']:<27.2f} bps |")
    print(f"| Net Suppression Tradeoff              | {total['net_tradeoff']:<27.2f} bps |")

    print("\n| Regime   | Sessions | Suppressed | Alpha Captured | Forgone | Slip Saved | Net |")
    print("| -------- | -------- | ---------- | -------------- | ------- | ---------- | --- |")
    for regime in ["NORMAL", "VOLATILE"]:
        bucket = by_regime[regime]
        print(
            f"| {regime:<8} | {bucket['sessions']:<8} | {bucket['suppressions']:<10} | "
            f"{bucket['captured_alpha']:<14.2f} | {bucket['forgone_alpha']:<7.2f} | "
            f"{bucket['slippage_saved']:<10.2f} | {bucket['net_tradeoff']:<5.2f} |"
        )

    recommendation = "KEEP"
    if total["net_tradeoff"] < -2.0:
        recommendation = "LOOSEN"
    elif total["net_tradeoff"] > 2.0 and total["suppressions"] > 0:
        recommendation = "TIGHTEN"

    print(f"\nPolicy read: {recommendation} the 0.5 bps suppression threshold.")


if __name__ == "__main__":
    asyncio.run(run_suppression_tradeoff_audit())
