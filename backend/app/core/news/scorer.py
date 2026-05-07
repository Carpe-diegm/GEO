import math
from typing import Dict, Any

MAX_NEWS_IMPACT = 0.2
DECAY_LAMBDA = 0.01

class NewsScorer:
    @staticmethod
    def calculate_alpha(stock_return: float, index_return: float) -> float:
        """
        Causal Event Impact: Subtracts market movement.
        """
        return stock_return - index_return

    @staticmethod
    def calculate_impact(base_score: float, time_delta_hours: float) -> float:
        """
        Restricts attribution to explicitly allowed EVENT_IMPACT_WINDOWs.
        Discards outside effects.
        """
        # Event Impact Windows: {1h, 4h, 1d(24h)}
        if time_delta_hours > 24.0:
            return 0.0 # Discard outside window
            
        decayed_score = base_score * math.exp(-DECAY_LAMBDA * time_delta_hours)
        final_impact = min(decayed_score, MAX_NEWS_IMPACT)
        
        if base_score < 0:
            final_impact = max(decayed_score, -MAX_NEWS_IMPACT)
            
        return final_impact
