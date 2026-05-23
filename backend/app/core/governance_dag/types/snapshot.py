from dataclasses import dataclass
from typing import Dict, Any

@dataclass(frozen=True)
class Snapshot:
    policy_id: str
    loi: int
    state: Dict[str, Any]
