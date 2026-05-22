from dataclasses import dataclass, asdict
from typing import List, Optional

EXECUTION_LINEAGE_SCHEMA_VERSION = "execution_lineage_v1"

@dataclass(frozen=True)
class ExecutionLineage:
    allocation_plan_id: str
    execution_request_id: str
    broker_order_id: Optional[str] = None
    execution_report_ids: List[str] = None
    reconciliation_id: Optional[str] = None

    def __post_init__(self):
        if self.execution_report_ids is None:
            object.__setattr__(self, "execution_report_ids", [])

    def to_dict(self) -> dict:
        d = asdict(self)
        d["schema_version"] = EXECUTION_LINEAGE_SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "ExecutionLineage":
        data_copy = data.copy()
        data_copy.pop("schema_version", None)
        return cls(**data_copy)
