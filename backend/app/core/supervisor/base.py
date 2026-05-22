from typing import Any
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum
import logging

logger = logging.getLogger(__name__)

class SupervisorStatus(str, Enum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    HALTED = "HALTED"

class BaseSupervisor(ABC):
    """
    Abstract base class for supervisory plugins wrapping the Allocator Core.
    """
    def __init__(self, name: str):
        self.name = name
        self.status = SupervisorStatus.HEALTHY
        self.last_heartbeat = None
        self.decision_count_window = [] # List of timestamps
        
        # Institutional File Logging
        self.file_logger = logging.getLogger(f"supervisor.{name}")
        fh = logging.FileHandler("supervisor.log")
        fh.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
        self.file_logger.addHandler(fh)
        self.file_logger.setLevel(logging.INFO)
        
    @abstractmethod
    async def process_intent(self, intent: Any, market_snapshot: dict) -> dict:
        """
        Intercepts an intent, checks guardrails, and calls the Allocator Core.
        """
        pass

    def check_rate_limit(self, max_per_minute: int = 20) -> bool:
        """
        Decision Rate Limiter: Protects against pathological loops.
        """
        now = datetime.now(timezone.utc).timestamp()
        # Keep only timestamps within last 60 seconds
        self.decision_count_window = [t for t in self.decision_count_window if now - t < 60]
        
        if len(self.decision_count_window) >= max_per_minute:
            logger.warning(f"SUPERVISOR [{self.name}]: Rate limit exceeded ({len(self.decision_count_window)} decisions/min)")
            return False
        
        self.decision_count_window.append(now)
        return True

    def on_heartbeat(self):
        self.last_heartbeat = datetime.now(timezone.utc)
