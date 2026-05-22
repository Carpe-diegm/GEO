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


SESSION_COUNT = 750
RANDOM_SEED = 1803
BANKING_SLIPPAGE_BASELINE_BPS = 12.1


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
            return "TELECOM", t_alpha
        return "IT", i_alpha

    if t_eligible:
        return "TELECOM", t_alpha

    if i_eligible:
        return "IT", i_alpha

    return None, 0.0


def _bucket() -> dict:
    return {
        "sessions": 0,
        "slot_assignments": 0,
        "total_alpha": 0.0,
        "telecom_wins": 0,
        "it_wins": 0,
        "banking_fills": 0,
        "banking_slippage_drift_sum": 0.0,
        "stressed_violations": 0,
        "stressed_blocked_expansions": 0,
    }


def _record_assignment(bucket: dict, sector: str, alpha: float):
    bucket["slot_assignments"] += 1
    bucket["total_alpha"] += alpha
    if sector == "TELECOM":
        bucket["telecom_wins"] += 1
    elif sector == "IT":
        bucket["it_wins"] += 1


async def run_live_stability_consolidation() -> None:
    random.seed(RANDOM_SEED)
    router = _make_router()
    total = _bucket()
    by_regime = {
        "NORMAL": _bucket(),
        "VOLATILE": _bucket(),
        "STRESSED": _bucket(),
    }
    skip_reasons = defaultdict(int)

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
        winner, winner_alpha = _winner_context(t_eligible, i_eligible, t_alpha, i_alpha)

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

        total["sessions"] += 1
        by_regime[regime]["sessions"] += 1

        if result.get("status") == "SKIPPED":
            for reason in result.get("reason_codes", []):
                skip_reasons[reason] += 1

        if sector == "BANKING" and result.get("status") == "FILLED":
            drift = live_slippage - BANKING_SLIPPAGE_BASELINE_BPS
            for bucket in (total, by_regime[regime]):
                bucket["banking_fills"] += 1
                bucket["banking_slippage_drift_sum"] += drift
            continue

        if sector in {"TELECOM", "IT"} and winner == sector:
            if regime == "STRESSED":
                if result.get("status") == "FILLED" and priority_info.selected:
                    total["stressed_violations"] += 1
                    by_regime[regime]["stressed_violations"] += 1
                else:
                    total["stressed_blocked_expansions"] += 1
                    by_regime[regime]["stressed_blocked_expansions"] += 1
                continue

            if result.get("status") == "FILLED" and priority_info.selected:
                _record_assignment(total, sector, winner_alpha)
                _record_assignment(by_regime[regime], sector, winner_alpha)

    alpha_per_slot = total["total_alpha"] / total["slot_assignments"] if total["slot_assignments"] else 0.0
    banking_drift = (
        total["banking_slippage_drift_sum"] / total["banking_fills"]
        if total["banking_fills"]
        else 0.0
    )

    print("\n### Phase 18C Live Stability Consolidation (750 Sessions)")
    print("| Metric                    | Value                       |")
    print("| ------------------------- | --------------------------- |")
    print(f"| Total Slot Assignments    | {total['slot_assignments']:<27} |")
    print(f"| Total Alpha               | {total['total_alpha']:<27.2f} bps |")
    print(f"| Alpha/Slot                | {alpha_per_slot:<27.2f} bps |")
    print(f"| Telecom Wins              | {total['telecom_wins']:<27} |")
    print(f"| IT Wins                   | {total['it_wins']:<27} |")
    print(f"| STRESSED Violations       | {total['stressed_violations']:<27} |")
    print(f"| STRESSED Blocked Expansions | {total['stressed_blocked_expansions']:<25} |")
    print(f"| Banking Fill Count        | {total['banking_fills']:<27} |")
    print(f"| Avg Banking Slippage Drift | {banking_drift:<26.2f} bps |")

    print("\n| Regime   | Sessions | Slots | Alpha | Alpha/Slot | Telecom | IT | Bank Fills | Bank Drift |")
    print("| -------- | -------- | ----- | ----- | ---------- | ------- | -- | ---------- | ---------- |")
    for regime in ["NORMAL", "VOLATILE", "STRESSED"]:
        bucket = by_regime[regime]
        regime_alpha_per_slot = (
            bucket["total_alpha"] / bucket["slot_assignments"]
            if bucket["slot_assignments"]
            else 0.0
        )
        regime_banking_drift = (
            bucket["banking_slippage_drift_sum"] / bucket["banking_fills"]
            if bucket["banking_fills"]
            else 0.0
        )
        print(
            f"| {regime:<8} | {bucket['sessions']:<8} | {bucket['slot_assignments']:<5} | "
            f"{bucket['total_alpha']:<5.2f} | {regime_alpha_per_slot:<10.2f} | "
            f"{bucket['telecom_wins']:<7} | {bucket['it_wins']:<2} | "
            f"{bucket['banking_fills']:<10} | {regime_banking_drift:<10.2f} |"
        )

    print("\n| Skip Reason                         | Count |")
    print("| ----------------------------------- | ----- |")
    for reason, count in sorted(skip_reasons.items()):
        print(f"| {reason:<35} | {count:<5} |")

    pass_candidate = (
        total["stressed_violations"] == 0
        and banking_drift <= 0.75
        and total["slot_assignments"] > 0
        and alpha_per_slot >= 4.5
    )
    policy_read = "PASS allocator v1 stability candidate" if pass_candidate else "REVIEW allocator stability"
    print(f"\nPolicy read: {policy_read}.")


if __name__ == "__main__":
    asyncio.run(run_live_stability_consolidation())
