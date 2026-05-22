import time
from collections import deque
from dataclasses import dataclass, asdict
from typing import Optional, List, Dict, Any

EXECUTION_TELEMETRY_SCHEMA_VERSION = "execution_telemetry_v1"

@dataclass(frozen=True)
class ExecutionTelemetryEvent:
    timestamp: float
    symbol: str
    side: str
    expected_qty: int
    filled_qty: int
    avg_fill_price: float
    slippage_bps: float
    broker_latency_ms: float
    reconciliation_state: str
    execution_lifecycle_state: str
    exchange_latency_ms: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ExecutionTelemetryEvent":
        return cls(**data)

class ExecutionTelemetryTracker:
    """
    Tracks and aggregates execution-specific observability telemetry metrics.
    Observational-only to prevent leakage back into allocator logic.
    """
    def __init__(self, max_events: int = 1000):
        self.events: deque[ExecutionTelemetryEvent] = deque(maxlen=max_events)

    def record_event(self, event: ExecutionTelemetryEvent):
        """Append an execution telemetry event."""
        self.events.append(event)

    def get_slippage_summary(self) -> Dict[str, float]:
        """Calculates statistical summary of execution slippage in basis points."""
        if not self.events:
            return {"avg_slippage_bps": 0.0, "max_slippage_bps": 0.0, "min_slippage_bps": 0.0}
        
        slippages = [e.slippage_bps for e in self.events]
        return {
            "avg_slippage_bps": round(sum(slippages) / len(slippages), 2),
            "max_slippage_bps": round(max(slippages), 2),
            "min_slippage_bps": round(min(slippages), 2)
        }

    def get_latency_summary(self) -> Dict[str, float]:
        """Calculates average and percentile latency metrics."""
        if not self.events:
            return {"avg_latency_ms": 0.0, "max_latency_ms": 0.0, "p95_latency_ms": 0.0}

        latencies = sorted([e.broker_latency_ms for e in self.events])
        n = len(latencies)
        p95_idx = max(0, min(n - 1, int(n * 0.95)))
        
        return {
            "avg_latency_ms": round(sum(latencies) / n, 2),
            "max_latency_ms": round(latencies[-1], 2),
            "p95_latency_ms": round(latencies[p95_idx], 2)
        }

    def get_fill_quality_summary(self) -> Dict[str, Any]:
        """Aggregates fill ratio and reconciliation status statistics."""
        if not self.events:
            return {"global_fill_ratio_pct": 0.0, "state_distribution": {}}

        total_expected = sum(e.expected_qty for e in self.events)
        total_filled = sum(e.filled_qty for e in self.events)
        global_fill_ratio = (total_filled / total_expected) * 100.0 if total_expected > 0 else 0.0

        state_counts = {}
        for e in self.events:
            state_counts[e.reconciliation_state] = state_counts.get(e.reconciliation_state, 0) + 1

        return {
            "global_fill_ratio_pct": round(global_fill_ratio, 2),
            "state_distribution": state_counts
        }

    def to_dashboard_payload(self) -> Dict[str, Any]:
        """Formats entire telemetry state for dashboard under v1 schema."""
        return {
            "schema_version": EXECUTION_TELEMETRY_SCHEMA_VERSION,
            "timestamp": time.time(),
            "event_count": len(self.events),
            "slippage": self.get_slippage_summary(),
            "latency": self.get_latency_summary(),
            "fill_quality": self.get_fill_quality_summary(),
            "recent_events": [e.to_dict() for e in list(self.events)[-10:]]
        }
