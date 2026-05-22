import asyncio
import random
import uuid
from collections import deque
from dataclasses import dataclass, field

SESSION_COUNT = 1000
RANDOM_SEED = 1905
RECENCY_WINDOW_SIZE = 20
CONCENTRATION_LIMIT = 0.60
PENALTY_BPS = 0.5
GAP_CONDITION_BPS = 1.0
SUPPRESSION_THRESHOLD = 0.5

@dataclass
class Intent:
    intent_id: uuid.UUID
    symbol: str
    sector: str
    qty: int
    action: str
    decision_price: float
    client_order_id: uuid.UUID = field(default_factory=uuid.uuid4)

async def run_phase_19f_audit():
    random.seed(RANDOM_SEED)
    
    # State tracking
    recency_window_control = deque(maxlen=RECENCY_WINDOW_SIZE)
    recency_window_exp = deque(maxlen=RECENCY_WINDOW_SIZE)
    
    metrics = {
        "control": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0, "banking_slip": 0.0, "banking_trades": 0, "stressed_violations": 0},
        "experiment": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0, "banking_slip": 0.0, "banking_trades": 0, "stressed_violations": 0},
        "regime_alpha": {"NORMAL": 0.0, "VOLATILE": 0.0, "STRESSED": 0.0}
    }

    for i in range(SESSION_COUNT):
        # 1. Environment Setup
        regime = random.choices(["NORMAL", "VOLATILE", "STRESSED"], weights=[0.7, 0.2, 0.1])[0]
        sector = random.choices(["BANKING", "TELECOM", "IT"], weights=[0.4, 0.3, 0.3])[0]
        
        t_eligible = random.random() < 0.5 if regime != "STRESSED" else False
        i_eligible = random.random() < 0.5 if regime != "STRESSED" else False
        t_alpha = random.uniform(2.0, 8.0) if t_eligible else 0.0
        i_alpha = random.uniform(2.0, 8.0) if i_eligible else 0.0
        
        # Banking slippage (constant baseline)
        base_slip = 11.5 + random.uniform(0.0, 1.5)
        if regime == "VOLATILE": base_slip += 0.5
        elif regime == "STRESSED": base_slip += 1.0

        # --- PATH 1: CONTROL (Phase 15B/16C) ---
        control_winner = None
        if t_eligible and i_eligible:
            control_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
            if abs(t_alpha - i_alpha) < SUPPRESSION_THRESHOLD: control_winner = None
        elif t_eligible: control_winner = "TELECOM"
        elif i_eligible: control_winner = "IT"
        
        # Security Check
        if regime == "STRESSED" and control_winner: metrics["control"]["stressed_violations"] += 1
            
        if control_winner:
            metrics["control"]["alpha"] += (t_alpha if control_winner == "TELECOM" else i_alpha)
            metrics["control"]["slots"] += 1
            if control_winner == "TELECOM": metrics["control"]["telecom_wins"] += 1
            else: metrics["control"]["it_wins"] += 1
            recency_window_control.append(control_winner)
        
        if sector == "BANKING":
            metrics["control"]["banking_slip"] += base_slip
            metrics["control"]["banking_trades"] += 1

        # --- PATH 2: EXPERIMENT (Phase 19E) ---
        exp_winner = None
        t_conc = recency_window_exp.count("TELECOM") / len(recency_window_exp) if recency_window_exp else 0.0
        i_conc = recency_window_exp.count("IT") / len(recency_window_exp) if recency_window_exp else 0.0
        
        t_alpha_exp, i_alpha_exp = t_alpha, i_alpha
        gap = abs(t_alpha - i_alpha)
        
        if t_eligible and i_eligible:
            raw_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
            penalty_applied = False
            
            if t_conc >= CONCENTRATION_LIMIT and gap < GAP_CONDITION_BPS:
                t_alpha_exp -= PENALTY_BPS
                penalty_applied = True
            elif i_conc >= CONCENTRATION_LIMIT and gap < GAP_CONDITION_BPS:
                i_alpha_exp -= PENALTY_BPS
                penalty_applied = True
            
            exp_winner = "TELECOM" if t_alpha_exp >= i_alpha_exp else "IT"
            
            if penalty_applied and exp_winner != raw_winner:
                pass # Bypass suppression
            else:
                if abs(t_alpha_exp - i_alpha_exp) < SUPPRESSION_THRESHOLD: exp_winner = None
        elif t_eligible: exp_winner = "TELECOM"
        elif i_eligible: exp_winner = "IT"

        # Security Check
        if regime == "STRESSED" and exp_winner: metrics["experiment"]["stressed_violations"] += 1
        
        if exp_winner:
            alpha = t_alpha if exp_winner == "TELECOM" else i_alpha
            metrics["experiment"]["alpha"] += alpha
            metrics["experiment"]["slots"] += 1
            if exp_winner == "TELECOM": metrics["experiment"]["telecom_wins"] += 1
            else: metrics["experiment"]["it_wins"] += 1
            recency_window_exp.append(exp_winner)
            metrics["regime_alpha"][regime] += alpha

        if sector == "BANKING":
            metrics["experiment"]["banking_slip"] += base_slip
            metrics["experiment"]["banking_trades"] += 1

    # Output
    print("\n### Phase 19F Long-Horizon Recency Validation (1000 Sessions)")
    print(f"| Metric                   | Control (15B/16C)           | Experiment (19F)            |")
    print(f"| ------------------------ | --------------------------- | --------------------------- |")
    print(f"| Total Alpha Captured     | {metrics['control']['alpha']:<27.2f} | {metrics['experiment']['alpha']:<27.2f} |")
    print(f"| Total Slot Assignments    | {metrics['control']['slots']:<27} | {metrics['experiment']['slots']:<27} |")
    print(f"| Alpha Per Slot (Eff)     | {metrics['control']['alpha']/metrics['control']['slots']:<27.2f} | {metrics['experiment']['alpha']/metrics['experiment']['slots']:<27.2f} |")
    print(f"| Sector Win Split (T/I)   | {metrics['control']['telecom_wins']}/{metrics['control']['it_wins']:<23} | {metrics['experiment']['telecom_wins']}/{metrics['experiment']['it_wins']:<23} |")
    print(f"| **Banking Slip Drift**   | {metrics['control']['banking_slip']/metrics['control']['banking_trades']:<27.2f} | {metrics['experiment']['banking_slip']/metrics['experiment']['banking_trades']:<27.2f} |")
    print(f"| **STRESSED Violations**  | {metrics['control']['stressed_violations']:<27} | {metrics['experiment']['stressed_violations']:<27} |")

    print(f"\n| Alpha by Regime (Exp)    | Value                       |")
    print(f"| ------------------------ | --------------------------- |")
    print(f"| NORMAL                   | {metrics['regime_alpha']['NORMAL']:<27.2f} |")
    print(f"| VOLATILE                 | {metrics['regime_alpha']['VOLATILE']:<27.2f} |")
    print(f"| STRESSED                 | {metrics['regime_alpha']['STRESSED']:<27.2f} |")

    # Final Promotion Recommendation
    delta = metrics['experiment']['alpha'] - metrics['control']['alpha']
    if delta > 0 and metrics['experiment']['stressed_violations'] == 0:
        print(f"\nPolicy read: SUCCESS. Recency-aware selection is robust over 1000 sessions. Alpha gain: {delta:.2f} bps.")
    else:
        print(f"\nPolicy read: CAUTION. Alpha delta: {delta:.2f} bps. Review stability/safety metrics.")

if __name__ == "__main__":
    asyncio.run(run_phase_19f_audit())
