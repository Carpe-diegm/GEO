from dataclasses import dataclass
from typing import Dict, Any, Optional

@dataclass(frozen=True)
class Policy:
    policy_id: str
    version_loi: int
    status: str
    thresholds: Dict[str, float]
    hysteresis_spec: Dict[str, Any]
