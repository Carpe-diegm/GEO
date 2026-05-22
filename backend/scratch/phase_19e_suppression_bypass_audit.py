import asyncio
import random
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock

SESSION_COUNT = 500
RANDOM_SEED = 1904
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

async def run_phase_19e_audit():
    random.seed(RANDOM_SEED)
    
    # State tracking
    recency_window_control = deque(maxlen=RECENCY_WINDOW_SIZE)
    recency_window_19d = deque(maxlen=RECENCY_WINDOW_SIZE)
    recency_window_19e = deque(maxlen=RECENCY_WINDOW_SIZE)
    
    metrics = {
        "control": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0},
        "19d": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0, "suppressions": 0},
        "19e": {"alpha": 0.0, "slots": 0, "telecom_wins": 0, "it_wins": 0, "bypasses": 0},
        "penalty_triggers": 0,
        "switches": 0
    }

    for i in range(SESSION_COUNT):
        # 1. Environment Setup
        t_eligible = random.random() < 0.5
        i_eligible = random.random() < 0.5
        t_alpha = random.uniform(2.0, 8.0) if t_eligible else 0.0
        i_alpha = random.uniform(2.0, 8.0) if i_eligible else 0.0
        
        # --- PATH 1: CONTROL ---
        control_winner = None
        if t_eligible and i_eligible:
            control_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
            if abs(t_alpha - i_alpha) < SUPPRESSION_THRESHOLD:
                control_winner = None
        elif t_eligible: control_winner = "TELECOM"
        elif i_eligible: control_winner = "IT"
            
        if control_winner:
            metrics["control"]["alpha"] += (t_alpha if control_winner == "TELECOM" else i_alpha)
            metrics["control"]["slots"] += 1
            if control_winner == "TELECOM": metrics["control"]["telecom_wins"] += 1
            else: metrics["control"]["it_wins"] += 1
            recency_window_control.append(control_winner)

        # --- PATH 2: 19D (Penalty + Suppression Interaction) ---
        d_winner = None
        t_conc_d = recency_window_19d.count("TELECOM") / len(recency_window_19d) if recency_window_19d else 0.0
        i_conc_d = recency_window_19d.count("IT") / len(recency_window_19d) if recency_window_19d else 0.0
        
        t_alpha_d, i_alpha_d = t_alpha, i_alpha
        gap = abs(t_alpha - i_alpha)
        
        if t_eligible and i_eligible:
            if t_conc_d >= CONCENTRATION_LIMIT and gap < GAP_CONDITION_BPS: t_alpha_d -= PENALTY_BPS
            elif i_conc_d >= CONCENTRATION_LIMIT and gap < GAP_CONDITION_BPS: i_alpha_d -= PENALTY_BPS
            
            d_winner = "TELECOM" if t_alpha_d >= i_alpha_d else "IT"
            if abs(t_alpha_d - i_alpha_d) < SUPPRESSION_THRESHOLD:
                d_winner = None
                metrics["19d"]["suppressions"] += 1
        elif t_eligible: d_winner = "TELECOM"
        elif i_eligible: d_winner = "IT"

        if d_winner:
            metrics["19d"]["alpha"] += (t_alpha if d_winner == "TELECOM" else i_alpha)
            metrics["19d"]["slots"] += 1
            if d_winner == "TELECOM": metrics["19d"]["telecom_wins"] += 1
            else: metrics["19d"]["it_wins"] += 1
            recency_window_19d.append(d_winner)

        # --- PATH 3: 19E (Penalty + Suppression Bypass) ---
        e_winner = None
        t_conc_e = recency_window_19e.count("TELECOM") / len(recency_window_19e) if recency_window_19e else 0.0
        i_conc_e = recency_window_19e.count("IT") / len(recency_window_19e) if recency_window_19e else 0.0
        
        t_alpha_e, i_alpha_e = t_alpha, i_alpha
        
        if t_eligible and i_eligible:
            raw_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
            
            penalty_applied = False
            if t_conc_e >= CONCENTRATION_LIMIT and gap < GAP_CONDITION_BPS:
                t_alpha_e -= PENALTY_BPS
                penalty_applied = True
            elif i_conc_e >= CONCENTRATION_LIMIT and gap < GAP_CONDITION_BPS:
                i_alpha_e -= PENALTY_BPS
                penalty_applied = True
            
            e_winner = "TELECOM" if t_alpha_e >= i_alpha_e else "IT"
            
            # BYPASS LOGIC: If penalty flipped the winner, bypass suppression
            if penalty_applied and e_winner != raw_winner:
                metrics["19e"]["bypasses"] += 1
                # Assignment forced (do not apply suppression check)
            else:
                # Normal suppression check
                if abs(t_alpha_e - i_alpha_e) < SUPPRESSION_THRESHOLD:
                    e_winner = None
        elif t_eligible: e_winner = "TELECOM"
        elif i_eligible: e_winner = "IT"

        if e_winner:
            metrics["19e"]["alpha"] += (t_alpha if e_winner == "TELECOM" else i_alpha)
            metrics["19e"]["slots"] += 1
            if e_winner == "TELECOM": metrics["19e"]["telecom_wins"] += 1
            else: metrics["19e"]["it_wins"] += 1
            recency_window_19e.append(e_winner)

    # Output
    print("\n### Phase 19E Suppression Bypass Audit (500 Sessions)")
    print(f"| Metric                   | Control (15B) | 19D (Interference) | 19E (Bypass)      |")
    print(f"| ------------------------ | ------------- | ------------------ | ----------------- |")
    print(f"| Total Alpha              | {metrics['control']['alpha']:<13.2f} | {metrics['19d']['alpha']:<18.2f} | {metrics['19e']['alpha']:<17.2f} |")
    print(f"| Slot Assignments         | {metrics['control']['slots']:<13} | {metrics['19d']['slots']:<18} | {metrics['19e']['slots']:<17} |")
    print(f"| Alpha/Slot (Eff)         | {metrics['control']['alpha']/metrics['control']['slots']:<13.2f} | {metrics['19d']['alpha']/metrics['19d']['slots']:<18.2f} | {metrics['19e']['alpha']/metrics['19e']['slots']:<17.2f} |")
    print(f"| Win Split (T/I)          | {metrics['control']['telecom_wins']}/{metrics['control']['it_wins']:<11} | {metrics['19d']['telecom_wins']}/{metrics['19d']['it_wins']:<16} | {metrics['19e']['telecom_wins']}/{metrics['19e']['it_wins']:<15} |")
    
    print(f"\n| Interaction Metrics      | Path 19D | Path 19E |")
    print(f"| ------------------------ | -------- | -------- |")
    print(f"| Suppression Losses       | {metrics['19d']['suppressions']:<8} | N/A      |")
    print(f"| Penalty Bypasses         | N/A      | {metrics['19e']['bypasses']:<8} |")

    # Policy Read
    e_alpha_delta = metrics['19e']['alpha'] - metrics['control']['alpha']
    if e_alpha_delta >= -5.0: # Close enough to flat
        print(f"\nPolicy read: SUCCESS. Alpha loss in 19D was primarily a suppression artifact. 19E alpha delta: {e_alpha_delta:.2f} bps.")
    else:
        print(f"\nPolicy read: CAUTION. 19E still shows alpha degradation ({e_alpha_delta:.2f} bps). Review selection quality.")

if __name__ == "__main__":
    asyncio.run(run_phase_19e_audit())
