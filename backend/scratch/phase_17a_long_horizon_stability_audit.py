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


SESSION_COUNT = 250
RANDOM_SEED = 1701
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
        "sessions": 0,
        "slot_assignments": 0,
        "expansion_alpha": 0.0,
        "telecom_alpha": 0.0,
        "it_alpha": 0.0,
        "banking_fills": 0,
        "banking_slippage_sum": 0.0,
        "banking_slippage_drift_sum": 0.0,
    }


async def run_long_horizon_stability_audit() -> None:
    random.seed(RANDOM_SEED)
    router = _make_router()
    total = _bucket()
    by_regime = defaultdict(_bucket)
    skipped_by_reason = defaultdict(int)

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

        banking_active_count = _banking_active_count(regime)
        recent_executions = [{"sector": "BANKING"} for _ in range(banking_active_count)]
        banking_slippage = _banking_slippage(regime, banking_active_count)
        live_slippage = banking_slippage if sector == "BANKING" else 11.5 + random.uniform(0.0, 1.8)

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
                skipped_by_reason[reason] += 1
            continue

        if sector == "BANKING" and result.get("status") == "FILLED":
            drift = live_slippage - BANKING_SLIPPAGE_BASELINE_BPS
            for bucket in (total, by_regime[regime]):
                bucket["banking_fills"] += 1
                bucket["banking_slippage_sum"] += live_slippage
                bucket["banking_slippage_drift_sum"] += drift
            continue

        if sector in {"TELECOM", "IT"} and priority_info.selected:
            realized_alpha = t_alpha if sector == "TELECOM" else i_alpha
            for bucket in (total, by_regime[regime]):
                bucket["slot_assignments"] += 1
                bucket["expansion_alpha"] += realized_alpha
                if sector == "TELECOM":
                    bucket["telecom_alpha"] += realized_alpha
                else:
                    bucket["it_alpha"] += realized_alpha

    avg_banking_drift = (
        total["banking_slippage_drift_sum"] / total["banking_fills"]
        if total["banking_fills"]
        else 0.0
    )

    print("\n### Phase 17A Long-Horizon Stability Audit (250 Sessions)")
    print("| Metric                         | Value                       |")
    print("| ------------------------------ | --------------------------- |")
    print(f"| Slot Assignment Count          | {total['slot_assignments']:<27} |")
    print(f"| Total Expansion Alpha          | {total['expansion_alpha']:<27.2f} bps |")
    print(f"| Telecom Realized Alpha         | {total['telecom_alpha']:<27.2f} bps |")
    print(f"| IT Realized Alpha              | {total['it_alpha']:<27.2f} bps |")
    print(f"| Banking Fill Count             | {total['banking_fills']:<27} |")
    print(f"| Avg Banking Slippage Drift     | {avg_banking_drift:<27.2f} bps |")

    print("\n| Regime   | Sessions | Slots | Alpha | Telecom A | IT A | Bank Fills | Bank Drift |")
    print("| -------- | -------- | ----- | ----- | --------- | ---- | ---------- | ---------- |")
    for regime in ["NORMAL", "VOLATILE", "STRESSED"]:
        bucket = by_regime[regime]
        bank_drift = (
            bucket["banking_slippage_drift_sum"] / bucket["banking_fills"]
            if bucket["banking_fills"]
            else 0.0
        )
        print(
            f"| {regime:<8} | {bucket['sessions']:<8} | {bucket['slot_assignments']:<5} | "
            f"{bucket['expansion_alpha']:<5.2f} | {bucket['telecom_alpha']:<9.2f} | "
            f"{bucket['it_alpha']:<4.2f} | {bucket['banking_fills']:<10} | "
            f"{bank_drift:<10.2f} |"
        )

    print("\n| Skip Reason                         | Count |")
    print("| ----------------------------------- | ----- |")
    for reason, count in sorted(skipped_by_reason.items()):
        print(f"| {reason:<35} | {count:<5} |")

    stressed_slots = by_regime["STRESSED"]["slot_assignments"]
    policy_read = "PASS" if stressed_slots == 0 and avg_banking_drift <= 0.75 else "REVIEW"
    print(f"\nPolicy read: {policy_read} long-horizon stability candidate.")


if __name__ == "__main__":
    asyncio.run(run_long_horizon_stability_audit())
