from dataclasses import dataclass
from typing import Dict, Any

@dataclass(frozen=True)
class Telemetry:
    source: str
    metrics: Dict[str, Any]
    loi: int
