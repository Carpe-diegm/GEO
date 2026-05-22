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

async def run_confidence_audit():
    # 1. Setup Mocks
    validator = MagicMock(spec=PreTradeValidator)
    validator.validate_intent.return_value = {"valid": True, "reason_codes": []}
    
    paper_broker = AsyncMock(spec=PaperBrokerAdapter)
    paper_broker.place_order.return_value = {"fill_price": 100.0, "simulated_slippage_bps": 10.0}
    
    live_broker = MagicMock(spec=ZerodhaClient)
    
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
    
    telecom_observer = MagicMock(spec=TelecomExpandObserver)
    
    # 2. Initialize Router
    router = ExecutionRouter(
        validator, paper_broker, live_broker, rollback_monitor,
        adaptive_controller, decision_engine, regime_classifier,
        prioritizer, capacity_calibrator, telecom_observer
    )
    
    # 3. Simulation Data (50 sessions)
    results = []
    import backend.app.core.execution.router as router_module

    for i in range(50):
        intent_sector = random.choice(["TELECOM", "IT"])
        intent = Intent(uuid.uuid4(), f"SYM{i}", intent_sector, 100, "BUY", 1000.0)
        
        regime = random.choice(["NORMAL", "VOLATILE"])
        
        # Simulate varying alpha gaps
        # Case A: Tight (Low Confidence)
        # Case B: Clear (Medium/High Confidence)
        scenario = random.choice(["TIGHT", "CLEAR", "SINGLE"])
        
        if scenario == "TIGHT":
            t_alpha = random.uniform(2.0, 3.0)
            i_alpha = t_alpha + random.uniform(-0.4, 0.4)
            t_eligible = True
            i_eligible = True
        elif scenario == "CLEAR":
            t_alpha = random.uniform(2.0, 5.0)
            i_alpha = t_alpha + random.choice([random.uniform(1.6, 3.0), random.uniform(-3.0, -1.6)])
            t_eligible = True
            i_eligible = True
        else: # SINGLE
            t_eligible = random.random() < 0.5
            i_eligible = not t_eligible
            t_alpha = random.uniform(2.0, 5.0) if t_eligible else 0.0
            i_alpha = random.uniform(2.0, 5.0) if i_eligible else 0.0
            
        # Setup mocks
        router_module.get_market_phase = MagicMock(return_value=MarketPhase.NORMAL)
        router_module.is_telecom_expand_window_open = MagicMock(return_value=True)
        router.regime_observer.classify = MagicMock(return_value={
            "instant_state": regime,
            "smoothed_state": regime,
            "vol_bucket": 1.0
        })
        router.capacity_calibrator.evaluate = MagicMock(return_value={"effective_live_cap": 3})
        router.telecom_observer.evaluate_shadow_expand = MagicMock(return_value={
            "telecom_shadow_expand": t_eligible,
            "telecom_shadow_expand_alpha_bps": t_alpha
        })
        router.it_expand_observer.evaluate = MagicMock(return_value={
            "it_shadow_expand": i_eligible,
            "it_shadow_alpha_bps": i_alpha
        })
        
        router.live_broker.place_order = MagicMock(return_value={"fill_price": 100.0, "filled_qty": 10, "latency_ms": 10, "actual_slippage_bps": 11.5})
        
        # Prioritizer
        priority_info = MagicMock()
        priority_info.selected = False
        router.prioritizer.prioritize.return_value = [priority_info]
        
        # Run execution
        res = await router.execute(intent, {"recent_prices": [100.0]*10}, SystemMode.LIVE_TRADING, {}, [])
        
        # Confidence is logged in _persist_live_audit
        # We'll re-calculate for the audit script
        gap = abs(t_alpha - i_alpha) if (t_eligible or i_eligible) else 0.0
        bucket = "LOW" if gap < 0.5 else "MEDIUM" if gap <= 1.5 else "HIGH"
        
        results.append({
            "regime": regime,
            "scenario": scenario,
            "gap": gap,
            "bucket": bucket,
            "expanded": priority_info.selected
        })

    # Aggregation
    total_assignments = len([r for r in results if r["expanded"]])
    buckets = {"LOW": 0, "MEDIUM": 0, "HIGH": 0}
    for r in results:
        if r["expanded"]:
            buckets[r["bucket"]] += 1
            
    print("\n### Phase 16B Allocator Confidence Audit (50 Sessions)")
    print(f"| Metric                                | Value                       |")
    print(f"| ------------------------------------- | --------------------------- |")
    print(f"| Total Slot Assignments                | {total_assignments:<27} |")
    print(f"| Confidence: HIGH (> 1.5 bps)          | {buckets['HIGH']:<27} |")
    print(f"| Confidence: MEDIUM (0.5 - 1.5 bps)    | {buckets['MEDIUM']:<27} |")
    print(f"| Confidence: LOW (< 0.5 bps)           | {buckets['LOW']:<27} |")
    print(f"| HIGH-Confidence Ratio (%)             | {(buckets['HIGH']/total_assignments*100 if total_assignments > 0 else 0):<27.1f}% |")

if __name__ == "__main__":
    asyncio.run(run_confidence_audit())
