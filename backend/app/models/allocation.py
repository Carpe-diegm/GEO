from dataclasses import dataclass, field
from typing import Dict, Any, Optional
import time
import uuid
from backend.app.models.lifecycle import AllocationStatus

@dataclass
class AllocationPlan:
    """
    Mathematical allocation proposal emitted by the Allocator Core.
    Strictly deterministic and replayable.
    """
    intent_id: str
    symbol: str
    sector: str
    proposed_weight_pct: float
    proposed_capital_usd: float
    portfolio_snapshot_id: str
    allocator_version: str
    risk_budget_pct: float
    normalized_confidence: float
    allocation_reasoning: Dict[str, float]
    liquidity_constraint_applied: bool
    scaled_by_invariant: bool
    
    plan_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: float = field(default_factory=time.time)

@dataclass
class ExecutionDecision:
    """
    Governance outcome emitted by the Supervisor/Operator.
    Separated from AllocationPlan to preserve mathematical purity.
    """
    allocation_plan_id: str
    status: AllocationStatus
    decision_source: str # system, human
    approved_weight_pct: float
    approved_capital_usd: float
    resolved_at: float = field(default_factory=time.time)
