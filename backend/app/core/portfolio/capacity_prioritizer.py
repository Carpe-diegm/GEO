from dataclasses import dataclass
from typing import Dict, List, Any

@dataclass
class PrioritizedIntent:
    intent_id: str
    symbol: str
    sector: str
    decision_score: int
    priority_score: int
    execution_bonus: int
    diversification_bonus: int
    congestion_penalty: int
    selected: bool
    deferred_reason: str

class CapacityPrioritizer:
    """
    Ranks competing LIVE candidate intents when capital or sector concurrency limits are stressed.
    Formula: Priority Score = Decision Score + Execution Bonus + Diversification Bonus - Congestion Penalty
    """
    
    def __init__(self):
        pass

    def prioritize(
        self,
        candidate_intents: List[Dict[str, Any]],
        active_sectors: Dict[str, int],
        sector_caps: Dict[str, int]
    ) -> List[PrioritizedIntent]:
        """
        candidate_intents: list of dicts with keys: 
            'intent_id', 'symbol', 'sector', 'decision_score', 'expected_slippage_bps'
        active_sectors: dict mapping sector name to current active count (e.g., {'BANKING': 2, 'IT': 1})
        sector_caps: dict mapping sector name to its hard cap (e.g., {'BANKING': 3})
        """
        
        ranked_candidates = []
        
        for cand in candidate_intents:
            dec_score = cand.get('decision_score', 0)
            slip = cand.get('expected_slippage_bps', 15.0)
            sector = cand.get('sector', 'UNKNOWN')
            
            # 1. Execution Bonus
            if slip <= 13.0:
                exec_bonus = 4
            elif slip <= 15.0:
                exec_bonus = 2
            elif slip <= 17.0:
                exec_bonus = 0
            else:
                exec_bonus = -3
                
            # 2. Diversification Bonus
            div_bonus = 0 if active_sectors.get(sector, 0) > 0 else 3
            
            # 3. Congestion Penalty
            current_active = active_sectors.get(sector, 0)
            cap = sector_caps.get(sector, 100) # 100 if no cap
            
            cong_penalty = 0
            if current_active >= cap:
                cong_penalty = 8
            elif current_active == cap - 1:
                cong_penalty = 4
                
            # Total
            priority_score = dec_score + exec_bonus + div_bonus - cong_penalty
            
            ranked_candidates.append(PrioritizedIntent(
                intent_id=cand['intent_id'],
                symbol=cand['symbol'],
                sector=sector,
                decision_score=dec_score,
                priority_score=priority_score,
                execution_bonus=exec_bonus,
                diversification_bonus=div_bonus,
                congestion_penalty=cong_penalty,
                selected=False,
                deferred_reason=""
            ))
            
        # Phase 8C-B Guardrail: Priority Spread < 3 -> Keep FIFO
        # Assuming candidate_intents is passed in FIFO order, the first item is the FIFO winner.
        if not candidate_intents:
            return ranked_candidates
            
        fifo_winner_id = candidate_intents[0]['intent_id']
        
        # Sort descending by priority_score
        ranked_candidates.sort(key=lambda x: x.priority_score, reverse=True)
        
        if len(ranked_candidates) >= 2:
            top_1 = ranked_candidates[0]
            top_2 = ranked_candidates[1]
            
            # If the spread between top 2 is < 3 points, we override the priority winner with the FIFO winner
            if (top_1.priority_score - top_2.priority_score) < 3:
                # Find the FIFO winner and place it at the top
                fifo_index = next((i for i, rc in enumerate(ranked_candidates) if rc.intent_id == fifo_winner_id), 0)
                if fifo_index != 0:
                    fifo_winner = ranked_candidates.pop(fifo_index)
                    ranked_candidates.insert(0, fifo_winner)
                    # Although we fall back to FIFO, we can note it in the telemetry.
                    ranked_candidates[0].deferred_reason = "SELECTED_VIA_FIFO_FALLBACK"

        # Mark top 1 as selected
        ranked_candidates[0].selected = True
        for rc in ranked_candidates[1:]:
            rc.deferred_reason = "LOWER_PRIORITY_SCORE_OR_FIFO_OVERRIDE"
            
        return ranked_candidates
