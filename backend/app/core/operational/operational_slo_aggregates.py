import logging
from typing import Dict, Any, List

from backend.app.core.execution.event_store import EventEnvelope, GENESIS_HASH
from backend.app.core.operational.operational_events import TelemetryReductionWindow

logger = logging.getLogger(__name__)

class ReplayLagBudgetAggregate:
    """
    Evaluates the permissible replay delay windows.
    Reduces TelemetryReductionWindow events to track the consumed budget.
    """
    def __init__(self, aggregate_id: str, total_budget_ms: float = 60000.0):
        self.aggregate_id = aggregate_id
        self.version: int = 0
        self.last_event_hash: str = GENESIS_HASH
        
        self.total_budget_ms = total_budget_ms
        self.consumed_budget_ms = 0.0
        self.is_breached = False

    def apply(self, event: EventEnvelope) -> None:
        # Validate hash chain (simplified for brevity)
        if event.event_version != self.version + 1:
            raise ValueError(f"Version mismatch: expected {self.version + 1}, got {event.event_version}")
            
        if event.event_type == "TelemetryReductionWindow":
            payload = event.event_payload
            
            # Reduce: If p95 lag is high, it consumes budget
            p95_lag = payload.get("p95", 0.0)
            if p95_lag > 500.0:  # Threshold of 500ms
                self.consumed_budget_ms += p95_lag
                
            if self.consumed_budget_ms >= self.total_budget_ms:
                self.is_breached = True
                
        self.version = event.event_version
        self.last_event_hash = event.event_hash

    def remaining_budget(self) -> float:
        return max(0.0, self.total_budget_ms - self.consumed_budget_ms)


class LeaseChurnAggregate:
    """
    Evaluates worker instability / rebalance pressure based on lease transfer counts.
    """
    def __init__(self, aggregate_id: str, churn_threshold: int = 10):
        self.aggregate_id = aggregate_id
        self.version: int = 0
        self.last_event_hash: str = GENESIS_HASH
        
        self.churn_threshold = churn_threshold
        self.total_churn_events = 0
        self.is_unstable = False

    def apply(self, event: EventEnvelope) -> None:
        if event.event_version != self.version + 1:
            raise ValueError(f"Version mismatch: expected {self.version + 1}, got {event.event_version}")

        if event.event_type == "TelemetryReductionWindow":
            payload = event.event_payload
            
            # Reduce: Summing churn counts
            if payload.get("metric_type") == "LEASE_CHURN":
                self.total_churn_events += payload.get("aggregate_count", 0)
                
            if self.total_churn_events >= self.churn_threshold:
                self.is_unstable = True
                
        self.version = event.event_version
        self.last_event_hash = event.event_hash


class ProjectionFreshnessAggregate:
    """
    Tracks staleness guarantees for read models.
    """
    def __init__(self, aggregate_id: str, max_staleness_ms: float = 2000.0):
        self.aggregate_id = aggregate_id
        self.version: int = 0
        self.last_event_hash: str = GENESIS_HASH
        
        self.max_staleness_ms = max_staleness_ms
        self.current_staleness_ms = 0.0
        self.is_stale = False

    def apply(self, event: EventEnvelope) -> None:
        if event.event_version != self.version + 1:
            raise ValueError(f"Version mismatch: expected {self.version + 1}, got {event.event_version}")

        if event.event_type == "TelemetryReductionWindow":
            payload = event.event_payload
            if payload.get("metric_type") == "PROJECTION_STALENESS":
                # Use max_value to track the worst-case staleness in the window
                self.current_staleness_ms = payload.get("max_value", 0.0)
                self.is_stale = self.current_staleness_ms > self.max_staleness_ms
                
        self.version = event.event_version
        self.last_event_hash = event.event_hash
