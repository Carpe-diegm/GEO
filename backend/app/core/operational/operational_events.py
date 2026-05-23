import dataclasses
from typing import Dict, Any, List

@dataclasses.dataclass(frozen=True)
class TelemetryReductionWindow:
    """
    Batched telemetry event to preserve lineage without cardinality explosion.
    Tracks aggregations over a specific time window.
    """
    window_start: str
    window_end: str
    metric_type: str
    aggregate_count: int
    p50: float
    p95: float
    max_value: float
    drift: float
    anomaly_flags: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TelemetryReductionWindow":
        return cls(**data)


@dataclasses.dataclass(frozen=True)
class GovernanceIntent:
    """
    Represents a recommended action or policy evaluation.
    This is an intent, NOT the execution of the action.
    """
    intent_type: str
    target_aggregate_id: str
    policy_name: str
    reason: str
    parameters: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GovernanceIntent":
        return cls(**data)


@dataclasses.dataclass(frozen=True)
class GovernanceAction:
    """
    Represents the execution of a previously evaluated GovernanceIntent.
    """
    action_type: str
    target_aggregate_id: str
    intent_causation_id: str
    result_status: str
    applied_parameters: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GovernanceAction":
        return cls(**data)
