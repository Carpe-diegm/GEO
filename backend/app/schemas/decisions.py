from pydantic import BaseModel
from typing import List, Dict, Any, Optional

class SignalResponse(BaseModel):
    symbol: str
    timeframe: str
    signal_type: str
    strength: float
    metadata: Optional[Dict[str, Any]] = None

class RiskProfileResponse(BaseModel):
    symbol: str
    allowed: bool
    max_shares: int = 0
    risk_amount: float = 0.0
    reason: str

class DecisionResponse(BaseModel):
    symbol: str
    action: str
    confidence: float
    risk_level: str
    reason_codes: List[str]
    input_snapshot: Dict[str, Any]
