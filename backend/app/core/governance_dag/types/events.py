from dataclasses import dataclass
from typing import Any, Dict, Literal

EventType = Literal[
    "PolicyCreated",
    "PolicyUpdated",
    "PolicySuspended",
    "TelemetryEvent",
    "PolicySnapshotMaterialized",
    "LogicalTickIssued",
]

@dataclass(frozen=True)
class Event:
    """
    Canonical immutable event envelope.
    All system events MUST inherit from this structure.
    """
    type: EventType
    loi: int
    payload: Dict[str, Any]
