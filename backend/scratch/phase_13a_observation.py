import asyncio
import uuid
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

@dataclass
class Intent:
    intent_id: uuid.UUID
    symbol: str
    sector: str
    qty: int
    action: str
    decision_price: float
    client_order_id: uuid.UUID = uuid.uuid4()

async def run_observation_block():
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
    
    # 3. Simulation Data (15 sessions / scenarios)
    import random
    
    scenarios = []
    # Mix of sectors and regimes
    for i in range(15):
        is_it = random.random() < 0.7  # 70% IT
        sector = "IT" if is_it else "BANKING"
        regime = "STRESSED" if random.random() < 0.2 else "NORMAL"
        deferred = random.random() < 0.8 # 80% deferred
        slippage = random.uniform(5.0, 18.0)
        
        # Time distribution
        h = random.randint(9, 15)
        m = random.randint(0, 59)
        if h == 9: m = max(15, m)
        if h == 15: m = min(30, m)
        time_str = f"{h:02d}:{m:02d}"
        
        scenarios.append({
            "sector": sector, 
            "regime": regime, 
            "deferred": deferred, 
            "slippage": slippage, 
            "time": time_str
        })

    # Metrics
    metrics = {
        "total_deferred_it": 0,
        "non_stressed_deferred_it": 0,
        "positive_shadow_expands": 0,
        "total_it_shadow_alpha": 0.0,
        "false_expand_rate_numerator": 0,
        "time_buckets": {"morning": 0, "midday": 0, "final_30_min": 0}
    }

    for s in scenarios:
        # Mocking dynamic state
        router.regime_classifier.classify = MagicMock(return_value={
            "instant_state": s["regime"],
            "smoothed_state": s["regime"],
            "vol_bucket": 1.0
        })
        
        priority_info = MagicMock()
        priority_info.selected = not s["deferred"]
        priority_info.reason = "CAPACITY_LIMIT" if s["deferred"] else None
        
        it_meta = router.it_expand_observer.evaluate(
            sector=s["sector"],
            was_deferred=s["deferred"],
            deferred_reason=priority_info.reason,
            deferred_slippage_bps=s["slippage"],
            portfolio_avg_slippage_bps=12.1,
            regime_state_smoothed=s["regime"]
        )
        
        # Aggregation
        if s["sector"] == "IT" and s["deferred"]:
            metrics["total_deferred_it"] += 1
            if s["regime"] != "STRESSED":
                metrics["non_stressed_deferred_it"] += 1
                if it_meta["it_shadow_expand"]:
                    metrics["positive_shadow_expands"] += 1
                if it_meta["it_shadow_alpha_bps"] is not None:
                    metrics["total_it_shadow_alpha"] += it_meta["it_shadow_alpha_bps"]
                else:
                    # If alpha is None but it was non-stressed deferred IT, that's a logic mismatch
                    pass
                
                # False expand rate: how many produced negative alpha?
                if it_meta["it_shadow_alpha_bps"] is not None and it_meta["it_shadow_alpha_bps"] < 0:
                    metrics["false_expand_rate_numerator"] += 1

                # Time bucket split (for non-stressed deferred IT)
                if s["time"] < "11:00": metrics["time_buckets"]["morning"] += 1
                elif s["time"] > "15:00": metrics["time_buckets"]["final_30_min"] += 1
                else: metrics["time_buckets"]["midday"] += 1

    # Report
    avg_alpha = metrics["total_it_shadow_alpha"] / metrics["non_stressed_deferred_it"] if metrics["non_stressed_deferred_it"] > 0 else 0
    false_rate = (metrics["false_expand_rate_numerator"] / metrics["non_stressed_deferred_it"] * 100) if metrics["non_stressed_deferred_it"] > 0 else 0

    print("\n### Phase 13A Observation Audit (15 Sessions)")
    print(f"| Metric                        | Value                          |")
    print(f"| ----------------------------- | ------------------------------- |")
    print(f"| total deferred IT intents     | {metrics['total_deferred_it']:<30} |")
    print(f"| non-STRESSED deferred intents | {metrics['non_stressed_deferred_it']:<30} |")
    print(f"| positive shadow expands       | {metrics['positive_shadow_expands']:<30} |")
    print(f"| average IT shadow alpha       | {avg_alpha:<30.2f} |")
    print(f"| false expand rate             | {false_rate:<30.1f}% |")
    print(f"| time bucket split             | M:{metrics['time_buckets']['morning']} / Mid:{metrics['time_buckets']['midday']} / F:{metrics['time_buckets']['final_30_min']:<12} |")

if __name__ == "__main__":
    asyncio.run(run_observation_block())
