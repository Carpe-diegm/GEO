from datetime import datetime, timezone
import logging

logger = logging.getLogger(__name__)

class Guardrails:
    """
    Institutional guardrails for the GEO Supervisor.
    """
    def __init__(self, daily_paper_loss_limit: float = 1000.0):
        self.daily_paper_loss_limit = daily_paper_loss_limit
        self.cumulative_paper_loss = 0.0
        self.consecutive_stale_heartbeats = 0
        self.max_stale_heartbeats = 5
        self.regime_flips = [] # List of (timestamp, old_regime, new_regime)
        self.is_manual_kill = False

    def trigger_manual_kill(self):
        self.is_manual_kill = True
        logger.error("GUARDRAILS: Manual Kill Switch ACTIVATED by operator")

    def check_kill_switch(self) -> bool:
        """
        Catastrophic containment: Blocks if loss limit is hit or manual kill is active.
        """
        if self.is_manual_kill:
            return True
        if self.cumulative_paper_loss >= self.daily_paper_loss_limit:
            logger.error(f"GUARDRAILS: Daily paper loss limit hit ({self.cumulative_paper_loss:.2f})")
            return True
        return False

    def check_heartbeat(self, last_heartbeat: datetime) -> bool:
        """
        Stale-feed prevention: Blocks if price feed is dead.
        """
        if not last_heartbeat:
            return False
            
        now = datetime.now(timezone.utc)
        delta = (now - last_heartbeat).total_seconds()
        
        if delta > 10.0: # 10 second stale window
            self.consecutive_stale_heartbeats += 1
            if self.consecutive_stale_heartbeats >= self.max_stale_heartbeats:
                logger.error(f"GUARDRAILS: Stale feed detected ({delta:.2f}s delay)")
                return False
        else:
            self.consecutive_stale_heartbeats = 0
        return True

    def track_regime_stability(self, current_regime: str):
        """
        Monitors for regime spam flipping.
        """
        now = datetime.now(timezone.utc).timestamp()
        if not self.regime_flips or self.regime_flips[-1][2] != current_regime:
            old_regime = self.regime_flips[-1][2] if self.regime_flips else "INITIAL"
            self.regime_flips.append((now, old_regime, current_regime))
            
            # Check for instability: > 5 flips in last 5 minutes
            recent_flips = [f for f in self.regime_flips if now - f[0] < 300]
            if len(recent_flips) > 5:
                logger.warning(f"GUARDRAILS: Regime instability detected ({len(recent_flips)} flips/5min)")
                return False
        return True
