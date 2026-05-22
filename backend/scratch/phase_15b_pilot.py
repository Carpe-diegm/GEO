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

async def run_alpha_selection_pilot():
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
        intent = Intent(uuid.uuid4(), f"SYM{i}", random.choice(["BANKING", "TELECOM", "IT"]), 100, "BUY", 1000.0)
        
        regime = random.choice(["NORMAL", "VOLATILE"])
        telecom_expand_eligible_logic = random.random() < 0.7
        telecom_potential_alpha = random.uniform(2.0, 10.0) if telecom_expand_eligible_logic else 0.0
        
        it_expand_eligible_logic = random.random() < 0.7
        it_potential_alpha = random.uniform(2.0, 10.0) if it_expand_eligible_logic else 0.0
        
        # Setup mocks for this run
        router_module.get_market_phase = MagicMock(return_value=MarketPhase.NORMAL)
        router_module.is_telecom_expand_window_open = MagicMock(return_value=True)
        router.regime_observer.classify = MagicMock(return_value={
            "instant_state": regime,
            "smoothed_state": regime,
            "vol_bucket": 1.0
        })
        router.capacity_calibrator.evaluate = MagicMock(return_value={"effective_live_cap": 3})
        router.telecom_observer.evaluate_shadow_expand = MagicMock(return_value={
            "telecom_shadow_expand": telecom_expand_eligible_logic,
            "telecom_shadow_expand_alpha_bps": telecom_potential_alpha
        })
        router.it_expand_observer.evaluate = MagicMock(return_value={
            "it_shadow_expand": it_expand_eligible_logic,
            "it_shadow_alpha_bps": it_potential_alpha
        })
        
        router.live_broker.place_order = MagicMock(return_value={"fill_price": 100.0, "filled_qty": 10, "latency_ms": 10, "actual_slippage_bps": 11.5})
        
        # Prioritizer select
        priority_info = MagicMock()
        priority_info.selected = False # Start deferred to allow expansion
        router.prioritizer.prioritize.return_value = [priority_info]
        
        # Run execution
        res = await router.execute(intent, {"recent_prices": [100.0]*10}, SystemMode.LIVE_TRADING, {}, [])
        
        expanded = priority_info.selected
        hypothetical_winner = "TELECOM" if (telecom_potential_alpha >= it_potential_alpha and telecom_expand_eligible_logic) else "IT" if it_expand_eligible_logic else None

        results.append({
            "sector": intent.sector,
            "both_eligible": telecom_expand_eligible_logic and it_expand_eligible_logic,
            "expanded": expanded,
            "owner": "TELECOM" if (expanded and intent.sector == "TELECOM") else "IT" if (expanded and intent.sector == "IT") else None,
            "hypothetical_winner": hypothetical_winner,
            "t_alpha": telecom_potential_alpha,
            "i_alpha": it_potential_alpha
        })

    # Aggregation
    contention_cases = [r for r in results if r["both_eligible"]]
    expanded_count = len([r for r in results if r["expanded"]])
    
    # In 15B, efficiency should be 100% because the router ONLY expands if intent == winner
    correct_selection_count = len([r for r in results if r["expanded"] and r["owner"] == r["hypothetical_winner"]])
    efficiency_rate = (correct_selection_count / expanded_count * 100) if expanded_count > 0 else 100.0
    
    total_alpha = sum([r["t_alpha"] if r["owner"] == "TELECOM" else r["i_alpha"] if r["owner"] == "IT" else 0.0 for r in results])

    print("\n### Phase 15B Alpha-Selection Pilot (50 Sessions)")
    print(f"| Metric                                | Value                       |")
    print(f"| ------------------------------------- | --------------------------- |")
    print(f"| Selection Efficiency (Actual vs Best) | {efficiency_rate:<27.1f}% |")
    print(f"| Combined Expansion Alpha Captured     | {total_alpha:<27.2f} bps |")
    print(f"| Slot Contention Frequency             | {len(contention_cases):<27} |")
    print(f"| Total Slot Assignments                | {expanded_count:<27} |")

if __name__ == "__main__":
    asyncio.run(run_alpha_selection_pilot())
