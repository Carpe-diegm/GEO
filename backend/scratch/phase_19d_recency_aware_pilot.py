import asyncio
import random
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock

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

SESSION_COUNT = 500
RANDOM_SEED = 1904
RECENCY_WINDOW_SIZE = 20
CONCENTRATION_LIMIT = 0.60
PENALTY_BPS = 0.5
GAP_CONDITION_BPS = 1.0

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
    paper_broker.place_order.return_value = {"fill_price": 100.0, "simulated_slippage_bps": 10.0}
    rollback_monitor = MagicMock(spec=RollbackMonitor)
    rollback_monitor.is_global_fallback = False
    adaptive_controller = MagicMock(spec=AdaptiveLiquidityController)
    adaptive_controller.multipliers = {}
    decision_score = MagicMock()
    decision_score.action = "LIVE"
    decision_score.total_score = 8.5
    decision_engine = MagicMock(spec=DecisionScoringEngine)
    decision_engine.evaluate.return_value = decision_score
    regime_classifier = MagicMock(spec=RegimeClassifier)
    regime_classifier.detect_regime.return_value = "NORMAL"
    return ExecutionRouter(
        validator, paper_broker, MagicMock(spec=ZerodhaClient), rollback_monitor,
        adaptive_controller, decision_engine, regime_classifier,
        MagicMock(spec=CapacityPrioritizer), MagicMock(SectorCapacityCalibrator),
        MagicMock(TelecomExpandObserver)
    )

async def run_phase_19d_pilot():
    random.seed(RANDOM_SEED)
    router = _make_router()
    import backend.app.core.execution.router as router_module
    
    # State tracking
    recency_window_control = deque(maxlen=RECENCY_WINDOW_SIZE)
    recency_window_experiment = deque(maxlen=RECENCY_WINDOW_SIZE)
    
    metrics = {
        "control": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0},
        "experiment": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0},
        "penalty_triggers": 0,
        "switches": 0,
        "switch_gaps": []
    }

    for i in range(SESSION_COUNT):
        # 1. Environment Setup
        regime = random.choices(["NORMAL", "VOLATILE"], weights=[0.8, 0.2])[0]
        sector = random.choices(["TELECOM", "IT"], weights=[0.5, 0.5])[0]
        intent = Intent(uuid.uuid4(), f"SYM{i}", sector, 100, "BUY", 1000.0)
        
        # 2. Eligibility & Alpha Simulation
        t_eligible = random.random() < 0.5
        i_eligible = random.random() < 0.5
        t_alpha = random.uniform(2.0, 8.0) if t_eligible else 0.0
        i_alpha = random.uniform(2.0, 8.0) if i_eligible else 0.0
        
        # 3. CONTROL PATH (Phase 15B logic)
        control_winner = None
        if t_eligible and i_eligible:
            control_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
        elif t_eligible:
            control_winner = "TELECOM"
        elif i_eligible:
            control_winner = "IT"
            
        # Suppression check (Phase 16C)
        if t_eligible and i_eligible and abs(t_alpha - i_alpha) < 0.5:
            control_winner = None
            
        if control_winner:
            alpha = t_alpha if control_winner == "TELECOM" else i_alpha
            metrics["control"]["alpha"] += alpha
            metrics["control"]["slots"] += 1
            if control_winner == "TELECOM": metrics["control"]["telecom_wins"] += 1
            else: metrics["control"]["it_wins"] += 1
            recency_window_control.append(control_winner)

        # 4. EXPERIMENT PATH (Phase 19D logic)
        exp_winner = None
        # Recency Concentrations
        t_conc = recency_window_experiment.count("TELECOM") / len(recency_window_experiment) if recency_window_experiment else 0.0
        i_conc = recency_window_experiment.count("IT") / len(recency_window_experiment) if recency_window_experiment else 0.0
        
        t_alpha_adj = t_alpha
        i_alpha_adj = i_alpha
        
        alpha_gap = abs(t_alpha - i_alpha)
        penalty_active = False
        
        if t_eligible and i_eligible:
            # Conditional Penalty
            if t_conc >= CONCENTRATION_LIMIT and alpha_gap < GAP_CONDITION_BPS:
                t_alpha_adj -= PENALTY_BPS
                penalty_active = True
            elif i_conc >= CONCENTRATION_LIMIT and alpha_gap < GAP_CONDITION_BPS:
                i_alpha_adj -= PENALTY_BPS
                penalty_active = True
                
            if penalty_active: metrics["penalty_triggers"] += 1
            exp_winner = "TELECOM" if t_alpha_adj >= i_alpha_adj else "IT"
            
            # Did it switch?
            raw_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
            if exp_winner != raw_winner:
                metrics["switches"] += 1
                metrics["switch_gaps"].append(alpha_gap)
        elif t_eligible:
            exp_winner = "TELECOM"
        elif i_eligible:
            exp_winner = "IT"
            
        # Suppression check (Phase 16C) - use adjusted alpha? 
        # Actually suppression uses the winner's relative lead. 
        # User said "Apply the recency penalty only when raw alpha gap < 1.0 bps".
        if t_eligible and i_eligible and abs(t_alpha_adj - i_alpha_adj) < 0.5:
            exp_winner = None
            
        if exp_winner:
            alpha = t_alpha if exp_winner == "TELECOM" else i_alpha
            metrics["experiment"]["alpha"] += alpha
            metrics["experiment"]["slots"] += 1
            if exp_winner == "TELECOM": metrics["experiment"]["telecom_wins"] += 1
            else: metrics["experiment"]["it_wins"] += 1
            recency_window_experiment.append(exp_winner)

    # Output
    print("\n### Phase 19D Recency-Aware Suppression Pilot (500 Sessions)")
    print(f"| Metric                                | Control (15B)               | Experiment (19D)            |")
    print(f"| ------------------------------------- | --------------------------- | --------------------------- |")
    print(f"| Total Alpha Captured                  | {metrics['control']['alpha']:<27.2f} | {metrics['experiment']['alpha']:<27.2f} |")
    print(f"| Total Slot Assignments                | {metrics['control']['slots']:<27} | {metrics['experiment']['slots']:<27} |")
    print(f"| Alpha Per Slot (Efficiency)           | {metrics['control']['alpha']/metrics['control']['slots']:<27.2f} | {metrics['experiment']['alpha']/metrics['experiment']['slots']:<27.2f} |")
    print(f"| Sector Win Split (T/I)                | {metrics['control']['telecom_wins']}/{metrics['control']['it_wins']:<23} | {metrics['experiment']['telecom_wins']}/{metrics['experiment']['it_wins']:<23} |")
    
    print(f"\n| Secondary Metrics                     | Value                       |")
    print(f"| ------------------------------------- | --------------------------- |")
    print(f"| **Penalty Trigger Count**             | {metrics['penalty_triggers']:<27} |")
    print(f"| **Winner Switch Count**               | {metrics['switches']:<27} |")
    print(f"| Avg Gap of Switched Winners           | {sum(metrics['switch_gaps'])/len(metrics['switch_gaps']) if metrics['switches'] > 0 else 0:<27.2f} bps |")
    print(f"| Max Gap of Switched Winners           | {max(metrics['switch_gaps']) if metrics['switches'] > 0 else 0:<27.2f} bps |")

    # Policy Read
    alpha_gain = metrics['experiment']['alpha'] - metrics['control']['alpha']
    if alpha_gain > 0:
        print(f"\nPolicy read: SUCCESS. Recency-aware selection improved total alpha by {alpha_gain:.2f} bps.")
    else:
        print(f"\nPolicy read: NEUTRAL/CAUTION. Alpha delta: {alpha_gain:.2f} bps. Review switch quality.")

if __name__ == "__main__":
    asyncio.run(run_phase_19d_pilot())
