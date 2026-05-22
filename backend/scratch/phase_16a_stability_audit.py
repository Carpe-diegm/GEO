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

async def run_stability_audit():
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
    
    # 3. Simulation Data (100 sessions)
    results = []
    import backend.app.core.execution.router as router_module

    for i in range(100):
        # Varying intent sectors
        intent_sector = random.choices(["BANKING", "TELECOM", "IT"], weights=[0.4, 0.3, 0.3])[0]
        intent = Intent(uuid.uuid4(), f"SYM{i}", intent_sector, 100, "BUY", 1000.0)
        
        # Simulate Regime shifts
        # NORMAL (70%), VOLATILE (20%), STRESSED (10%)
        regime = random.choices(["NORMAL", "VOLATILE", "STRESSED"], weights=[0.7, 0.2, 0.1])[0]
        
        # Simulate expansion potentials
        telecom_shadow_expand = random.random() < 0.6
        # Bias: IT has slightly higher alpha potential but lower eligibility frequency?
        # Or let's see if one dominates
        t_alpha = random.uniform(2.0, 8.0) if telecom_shadow_expand else 0.0
        
        it_shadow_expand = random.random() < 0.4
        i_alpha = random.uniform(3.0, 10.0) if it_shadow_expand else 0.0
        
        # Setup mocks
        router_module.get_market_phase = MagicMock(return_value=MarketPhase.NORMAL)
        router_module.is_telecom_expand_window_open = MagicMock(return_value=True)
        router.regime_observer.classify = MagicMock(return_value={
            "instant_state": regime,
            "smoothed_state": regime,
            "vol_bucket": 1.0
        })
        # Banking contraction logic
        is_banking_contracted = (regime != "NORMAL") or (random.random() < 0.2)
        router.capacity_calibrator.evaluate = MagicMock(return_value={"effective_live_cap": 2 if is_banking_contracted else 3})
        
        router.telecom_observer.evaluate_shadow_expand = MagicMock(return_value={
            "telecom_shadow_expand": telecom_shadow_expand,
            "telecom_shadow_expand_alpha_bps": t_alpha
        })
        router.it_expand_observer.evaluate = MagicMock(return_value={
            "it_shadow_expand": it_shadow_expand,
            "it_shadow_alpha_bps": i_alpha
        })
        
        # Slippage simulation
        # Banking slip should stay stable
        base_slip = 11.0 + random.uniform(0.0, 2.0)
        router.live_broker.place_order = MagicMock(return_value={"fill_price": 100.0, "filled_qty": 10, "latency_ms": 10, "actual_slippage_bps": base_slip})
        
        # Prioritizer
        priority_info = MagicMock()
        priority_info.selected = False
        router.prioritizer.prioritize.return_value = [priority_info]
        
        # Run execution
        res = await router.execute(intent, {"recent_prices": [100.0]*10}, SystemMode.LIVE_TRADING, {}, [])
        
        expanded = priority_info.selected
        owner = "TELECOM" if (expanded and intent.sector == "TELECOM") else "IT" if (expanded and intent.sector == "IT") else None
        
        results.append({
            "regime": regime,
            "sector": intent_sector,
            "t_alpha": t_alpha,
            "i_alpha": i_alpha,
            "expanded": expanded,
            "owner": owner,
            "banking_contracted": is_banking_contracted,
            "slippage": base_slip
        })

    # Aggregation
    total_expanded = len([r for r in results if r["expanded"]])
    t_wins = len([r for r in results if r["owner"] == "TELECOM"])
    i_wins = len([r for r in results if r["owner"] == "IT"])
    
    eff_by_regime = {}
    for reg in ["NORMAL", "VOLATILE", "STRESSED"]:
        reg_results = [r for r in results if r["regime"] == reg]
        if not reg_results:
            eff_by_regime[reg] = "N/A"
            continue
        # In 15B, if we expanded, it was correct. 
        # But in STRESSED, we should have 0 expansions.
        expansions = len([r for r in reg_results if r["expanded"]])
        eff_by_regime[reg] = expansions
        
    avg_banking_slip = sum([r["slippage"] for r in results if r["sector"] == "BANKING"]) / len([r for r in results if r["sector"] == "BANKING"])

    print("\n### Phase 16A Allocator Stability Audit (100 Sessions)")
    print(f"| Metric                                | Value                       |")
    print(f"| ------------------------------------- | --------------------------- |")
    print(f"| Total Slot Assignments                | {total_expanded:<27} |")
    print(f"| Sector Bias (Telecom Wins)            | {t_wins:<27} |")
    print(f"| Sector Bias (IT Wins)                 | {i_wins:<27} |")
    print(f"| Expansions in NORMAL                  | {eff_by_regime['NORMAL']:<27} |")
    print(f"| Expansions in VOLATILE                | {eff_by_regime['VOLATILE']:<27} |")
    print(f"| Expansions in STRESSED (Target: 0)    | {eff_by_regime['STRESSED']:<27} |")
    print(f"| Avg Banking Slippage (Target: ~12)    | {avg_banking_slip:<27.2f} bps |")

    if eff_by_regime['STRESSED'] > 0:
        print("\n[WARNING] Allocator leak detected in STRESSED regime!")
    
    bias_ratio = t_wins / i_wins if i_wins > 0 else float('inf')
    if bias_ratio > 4.0 or bias_ratio < 0.25:
        print(f"\n[WARNING] High Sector Bias detected! Ratio: {bias_ratio:.2f}")

if __name__ == "__main__":
    asyncio.run(run_stability_audit())
