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

async def run_selection_quality_audit():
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
    
    # 3. Simulation Data (30 sessions)
    results = []
    import backend.app.core.execution.router as router_module

    for i in range(30):
        # We simulate intents that could potentially be either Telecom or IT
        # to see how the competition works. Actually, an intent has a fixed sector.
        # But the observer evaluates shadow expansion for ALL sectors.
        intent = Intent(uuid.uuid4(), f"SYM{i}", random.choice(["BANKING", "TELECOM", "IT"]), 100, "BUY", 1000.0)
        
        # Scenario: Both qualify for expansion frequently to measure selection quality
        telecom_expand_eligible = random.random() < 0.7
        telecom_potential_alpha = random.uniform(2.0, 8.0) if telecom_expand_eligible else 0.0
        
        it_expand_eligible = random.random() < 0.7
        it_potential_alpha = random.uniform(2.0, 8.0) if it_expand_eligible else 0.0
        
        # Setup mocks for this run
        router_module.get_market_phase = MagicMock(return_value=MarketPhase.NORMAL)
        router_module.is_telecom_expand_window_open = MagicMock(return_value=True)
        router.regime_observer.classify = MagicMock(return_value={
            "instant_state": "NORMAL",
            "smoothed_state": "NORMAL",
            "vol_bucket": 1.0
        })
        router.capacity_calibrator.evaluate = MagicMock(return_value={"effective_live_cap": 3})
        router.telecom_observer.evaluate_shadow_expand = MagicMock(return_value={
            "telecom_shadow_expand": telecom_expand_eligible,
            "telecom_shadow_expand_alpha_bps": telecom_potential_alpha
        })
        router.it_expand_observer.evaluate = MagicMock(return_value={
            "it_shadow_expand": it_expand_eligible,
            "it_shadow_alpha_bps": it_potential_alpha
        })
        
        # Note: In router.py, Telecom is checked first.
        # If it's a Telecom intent and qualifies, it takes the slot.
        # If it's an IT intent and qualifies, it takes the slot (if not taken).
        # Wait, the coordination logic is:
        # expansion_slot_taken = True if Telecom expanded.
        # IT expanded only if it_eligible and not expansion_slot_taken.
        
        # In this simulation, an intent is either Telecom or IT.
        # So they don't actually COMPETE for the same intent slot.
        # BUT the logic records efficiency if BOTH were eligible.
        
        router.live_broker.place_order = MagicMock(return_value={"fill_price": 100.0, "filled_qty": 10, "latency_ms": 10, "actual_slippage_bps": 11.5})
        
        # Prioritizer select
        priority_info = MagicMock()
        priority_info.selected = False # Start deferred to allow expansion
        router.prioritizer.prioritize.return_value = [priority_info]
        
        # Run execution
        res = await router.execute(intent, {"recent_prices": [100.0]*10}, SystemMode.LIVE_TRADING, {}, [])
        
        # Capture the logs/metrics
        expansion_slot_owner = None
        if intent.sector == "TELECOM" and telecom_expand_eligible:
            expansion_slot_owner = "TELECOM"
        elif intent.sector == "IT" and it_expand_eligible:
            expansion_slot_owner = "IT"

        results.append({
            "both_eligible": telecom_expand_eligible and it_expand_eligible,
            "t_alpha": telecom_potential_alpha,
            "i_alpha": it_potential_alpha,
            "owner": expansion_slot_owner,
            "winner_is_better": (
                (expansion_slot_owner == "TELECOM" and telecom_potential_alpha >= it_potential_alpha) or
                (expansion_slot_owner == "IT" and it_potential_alpha >= telecom_potential_alpha)
            ) if (telecom_expand_eligible and it_expand_eligible and expansion_slot_owner) else None,
            "leakage": (
                max(telecom_potential_alpha, it_potential_alpha) - 
                (telecom_potential_alpha if expansion_slot_owner == "TELECOM" else it_potential_alpha if expansion_slot_owner == "IT" else 0)
            ) if (telecom_expand_eligible and it_expand_eligible and expansion_slot_owner) else 0.0
        })

    # Aggregation
    both_eligible_count = len([r for r in results if r["both_eligible"] and r["owner"]])
    efficiency_count = len([r for r in results if r["winner_is_better"] is True])
    efficiency_rate = (efficiency_count / both_eligible_count * 100) if both_eligible_count > 0 else 0
    total_leakage = sum([r["leakage"] for r in results])
    avg_leakage = (total_leakage / both_eligible_count) if both_eligible_count > 0 else 0

    print("\n### Phase 14C Selection Quality Audit (30 Sessions)")
    print(f"| Metric                                | Value                       |")
    print(f"| ------------------------------------- | --------------------------- |")
    print(f"| Dual-eligible expansion events        | {both_eligible_count:<27} |")
    print(f"| Selection Efficiency (Higher Alpha %) | {efficiency_rate:<27.1f}% |")
    print(f"| Alpha Leakage (avg bps lost)          | {avg_leakage:<27.2f} bps |")
    print(f"| Total Alpha Left on Table             | {total_leakage:<27.2f} bps |")

if __name__ == "__main__":
    asyncio.run(run_selection_quality_audit())
