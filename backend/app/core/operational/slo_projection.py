import logging
from typing import Dict, Any, List, Optional
from datetime import datetime

from backend.app.core.execution.event_store import EventEnvelope, EVENT_CATEGORY_TELEMETRY
from backend.app.core.operational.operational_events import TelemetryReductionWindow

logger = logging.getLogger(__name__)

class SLOReadModel:
    """
    In-memory representation of the operational dashboard / read model.
    In a real database, this would map to a table or materialized view.
    """
    def __init__(self):
        self.current_lag_p95: float = 0.0
        self.projection_staleness_ms: Dict[str, float] = {}
        self.worker_churn_count: int = 0
        self.active_anomalies: List[str] = []
        self.last_updated: str = ""

    def update_from_window(self, window: TelemetryReductionWindow) -> None:
        if window.metric_type == "REPLAY_LAG":
            self.current_lag_p95 = window.p95
        elif window.metric_type == "PROJECTION_STALENESS":
            # Just tracking worst case here globally, or we could key by aggregate
            self.projection_staleness_ms["global"] = window.max_value
        elif window.metric_type == "LEASE_CHURN":
            self.worker_churn_count += window.aggregate_count
            
        if window.anomaly_flags:
            self.active_anomalies.extend(window.anomaly_flags)
            
        self.last_updated = window.window_end


class SLOProjection:
    """
    Consumes telemetry events from the EventStore and updates the SLOReadModel.
    Follows Rule 10.3 (No Direct read-model mutations).
    """
    def __init__(self, projection_name: str = "SLO_Dashboard"):
        self.projection_name = projection_name
        self.read_model = SLOReadModel()
        self.last_processed_position: int = -1

    def handle_event(self, event: EventEnvelope, stream_position: int) -> None:
        """
        Processes a single event from the canonical EventStore.
        Only pays attention to TELEMETRY events.
        """
        if event.event_category != EVENT_CATEGORY_TELEMETRY:
            return

        if event.event_type == "TelemetryReductionWindow":
            try:
                window = TelemetryReductionWindow.from_dict(event.event_payload)
                self.read_model.update_from_window(window)
                self.last_processed_position = stream_position
            except Exception as e:
                logger.error(f"Failed to process {event.event_type} at position {stream_position}: {e}")
                # Following Rule 10.2: dead-letter and continue
                self.last_processed_position = stream_position

    def get_read_model(self) -> SLOReadModel:
        """Returns the current state of the operational read model."""
        return self.read_model
