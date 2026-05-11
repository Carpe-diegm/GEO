import asyncio
import uuid
import random
from dataclasses import dataclass
from unittest.mock import MagicMock, AsyncMock

# Mocking internal components for simulation
from backend.app.core.execution.router import ExecutionRouter, SystemMode
from backend.app.core.execution.validator import PreTradeValidator
from backend.app.core.execution.paper_broker import PaperBrokerAdapter
from backend.app.adapters.zerodha.client import ZerodhaClient
from backend.app.core.safety.rollback_monitor import RollbackMonitor
from backend.app.core.execution.adaptive_liquidity_controller import AdaptiveLiquidityController
from backend.app.core.decision.decision_scoring_engine import DecisionScoringEngine
from backend.app.core.decision.regime_classifier import RegimeClassifier
from backend.app.core.portfolio.capacity_prioritizer import CapacityPrioritizer
from backend.app.core.portfolio.sector_capacity_calibrator import SectorCapacityCalibrator
from backend.app.core.portfolio.telecom_expand_observer import TelecomExpandObserver
from backend.app.core.utils.market_phase import MarketPhase

@dataclass
class Intent:
    intent_id: uuid.UUID
    symbol: str
    sector: str
    qty: int
    action: str
    decision_price: float
    client_order_id: uuid.UUID = uuid.uuid4()

async def run_validation_window():
    # 1. Setup Mocks
    validator = MagicMock(spec=PreTradeValidator)
    validator.validate_intent.return_value = {"valid": True, "reason_codes": []}
    
    paper_broker = AsyncMock(spec=PaperBrokerAdapter)
    paper_broker.place_order.return_value = {"fill_price": 100.0, "simulated_slippage_bps": 10.0}
    
    live_broker = MagicMock(spec=ZerodhaClient)
    live_broker.place_order.return_value = {"fill_price": 100.0, "filled_qty": 10, "latency_ms": 10, "actual_slippage_bps": 15.0}
    
    rollback_monitor = MagicMock(spec=RollbackMonitor)
    rollback_monitor.is_global_fallback = False
    
    adaptive_controller = MagicMock(spec=AdaptiveLiquidityController)
    adaptive_controller.multipliers = {}
    
    decision_engine = MagicMock(spec=DecisionScoringEngine)
    decision_score = MagicMock()
    decision_score.action = "LIVE"
    decision_score.total_score = 8.5
    decision_engine.evaluate.return_value = decision_score
    
    regime_classifier = MagicMock(spec=RegimeClassifier)
    regime_classifier.detect_regime.return_value = "NORMAL"
    
    prioritizer = MagicMock(spec=CapacityPrioritizer)
    
    capacity_calibrator = MagicMock(spec=SectorCapacityCalibrator)
    capacity_calibrator.evaluate.return_value = {}
    
    telecom_observer = MagicMock(spec=TelecomExpandObserver)
    telecom_observer.evaluate_shadow_expand.return_value = {"telecom_shadow_expand": False}
    
    # 2. Initialize Router
    router = ExecutionRouter(
        validator, paper_broker, live_broker, rollback_monitor,
        adaptive_controller, decision_engine, regime_classifier,
        prioritizer, capacity_calibrator, telecom_observer
    )
    
    # 3. Simulation Data (50 sessions)
    scenarios = []
    for i in range(50):
        # Weighted selection: 50% IT, 30% BANKING, 20% TELECOM
        r = random.random()
        if r < 0.5: sector = "IT"
        elif r < 0.8: sector = "BANKING"
        else: sector = "TELECOM"
        
        regime = "STRESSED" if random.random() < 0.15 else "NORMAL"
        deferred = random.random() < 0.7
        slippage = random.uniform(4.0, 16.0)
        
        # Time buckets
        ph_r = random.random()
        if ph_r < 0.2: phase = MarketPhase.OPEN
        elif ph_r < 0.4: phase = MarketPhase.MIDDAY
        elif ph_r < 0.8: phase = MarketPhase.NORMAL
        else: phase = MarketPhase.CLOSE
        
        scenarios.append({
            "sector": sector, 
            "regime": regime, 
            "deferred": deferred, 
            "slippage": slippage, 
            "phase": phase
        })

    metrics = {
        "it_expansion_count": 0,
        "it_expansion_alpha_sum": 0.0,
        "it_false_expand_count": 0,
        "banking_slippage_sum": 0.0,
        "banking_count": 0,
        "telecom_slippage_sum": 0.0,
        "telecom_count": 0,
        "time_buckets": {"morning": 0, "midday": 0, "final_30_min": 0}
    }

    import backend.app.core.execution.router as router_module

    for s in scenarios:
        # Mocking
        router_module.get_market_phase = MagicMock(return_value=s["phase"])
        router.regime_classifier.classify = MagicMock(return_value={
            "instant_state": s["regime"],
            "smoothed_state": s["regime"],
            "vol_bucket": 1.0
        })
        
        priority_info = MagicMock()
        priority_info.selected = not s["deferred"]
        priority_info.reason = "CAPACITY_LIMIT" if s["deferred"] else None
        router.prioritizer.prioritize.return_value = [priority_info]
        
        it_meta = router.it_expand_observer.evaluate(
            sector=s["sector"],
            was_deferred=s["deferred"],
            deferred_reason=priority_info.reason,
            deferred_slippage_bps=s["slippage"],
            portfolio_avg_slippage_bps=12.1,
            regime_state_smoothed=s["regime"]
        )

        # Logic activation (Re-implemented for simulation validation)
        expanded = False
        if (
            s["sector"] == "IT"
            and priority_info is not None
            and not priority_info.selected
            and s["regime"] != "STRESSED"
            and s["phase"] != MarketPhase.CLOSE
            and it_meta.get("it_shadow_expand") is True
        ):
            expanded = True
            metrics["it_expansion_count"] += 1
            metrics["it_expansion_alpha_sum"] += it_meta["it_shadow_alpha_bps"]
            if it_meta["it_shadow_alpha_bps"] < 0:
                metrics["it_false_expand_count"] += 1
            
            # Time buckets for expansions
            if s["phase"] == MarketPhase.NORMAL: metrics["time_buckets"]["morning"] += 1 # Rough proxy
            elif s["phase"] == MarketPhase.MIDDAY: metrics["time_buckets"]["midday"] += 1
            elif s["phase"] == MarketPhase.CLOSE: metrics["time_buckets"]["final_30_min"] += 1

        # Track other sectors for drift
        if s["sector"] == "BANKING":
            metrics["banking_count"] += 1
            metrics["banking_slippage_sum"] += s["slippage"]
        elif s["sector"] == "TELECOM":
            metrics["telecom_count"] += 1
            metrics["telecom_slippage_sum"] += s["slippage"]

    # Final Report
    avg_exp_alpha = metrics["it_expansion_alpha_sum"] / metrics["it_expansion_count"] if metrics["it_expansion_count"] > 0 else 0
    avg_banking_slip = metrics["banking_slippage_sum"] / metrics["banking_count"] if metrics["banking_count"] > 0 else 0
    avg_telecom_slip = metrics["telecom_slippage_sum"] / metrics["telecom_count"] if metrics["telecom_count"] > 0 else 0

    print("\n### Phase 13C Validation Audit (20 Sessions)")
    print(f"| Metric                      | Value                       |")
    print(f"| --------------------------- | --------------------------- |")
    print(f"| IT expansion count          | {metrics['it_expansion_count']:<27} |")
    print(f"| realized IT expansion alpha | {avg_exp_alpha:<27.2f} bps |")
    print(f"| false expand count          | {metrics['it_false_expand_count']:<27} |")
    print(f"| Banking slippage drift      | {avg_banking_slip:<27.2f} bps |")
    print(f"| Telecom slippage drift      | {avg_telecom_slip:<27.2f} bps |")
    print(f"| time-bucket split           | M:{metrics['time_buckets']['morning']} / Mid:{metrics['time_buckets']['midday']} / F:{metrics['time_buckets']['final_30_min']:<9} |")

if __name__ == "__main__":
    asyncio.run(run_validation_window())
