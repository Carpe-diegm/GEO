import time
import asyncio
import logging
from dataclasses import dataclass, field
from typing import Optional, Any, Dict
from backend.app.models.lifecycle import AllocationStatus

logger = logging.getLogger(__name__)

@dataclass
class PendingDecision:
    """Represents a decision waiting for human approval."""
    intent: Any
    result: Dict[str, Any]
    market_snapshot: Dict[str, Any]
    created_at: float = field(default_factory=time.monotonic)
    
    def get_age_ms(self) -> float:
        return (time.monotonic() - self.created_at) * 1000.0


class ApprovalQueue:
    """
    Asynchronous queue holding pending decisions.
    Configured for max size 1 to prevent operator overload and context rot.
    """
    def __init__(self, max_size: int = 1, timeout_s: float = 10.0, portfolio_manager = None):
        self.max_size = max_size
        self.timeout_s = timeout_s
        self.portfolio_manager = portfolio_manager
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=max_size)
        self._pending: Optional[PendingDecision] = None
        self._lock = asyncio.Lock()

    async def enqueue(self, decision: PendingDecision) -> bool:
        """
        Attempt to enqueue a decision. Returns True if queued, False if queue is full.
        """
        async with self._lock:
            if self._pending is not None:
                # Expire it manually if it's too old, making room
                if self._pending.get_age_ms() > self.timeout_s * 1000:
                    self._pending = None
                else:
                    return False
            self._pending = decision
            return True

    async def poll(self) -> Optional[PendingDecision]:
        """Check if there is a pending decision waiting for approval."""
        async with self._lock:
            if self._pending is None:
                return None
            
            # Check for expiration
            if self._pending.get_age_ms() > self.timeout_s * 1000:
                self._pending = None
                return None
                
            return self._pending

    async def resolve(self, status: str, source: str = "human", adjusted_weight_pct: Optional[float] = None) -> Optional[PendingDecision]:
        """
        Resolve the current pending decision.
        Returns the decision so it can be logged, or None if none was pending.
        """
        async with self._lock:
            if self._pending is None:
                return None
            
            decision = self._pending
            self._pending = None
            
            # Phase 23: Human Adjustment & ExecutionDecision Generation
            if status in ("HUMAN_APPROVED", "APPROVED", "ADJUSTED") and "allocation_plan" in decision.result:
                alloc_plan = decision.result["allocation_plan"]
                proposed_weight = alloc_plan.get("proposed_weight_pct", 0.0)
                
                approved_weight = proposed_weight
                if adjusted_weight_pct is not None:
                    # Supervisor only allows DOWNWARD adjustment or same (no optimization)
                    approved_weight = min(proposed_weight, max(0.0, adjusted_weight_pct))
                    if approved_weight < proposed_weight:
                        status = "HUMAN_ADJUSTED"
                
                decision.result["approved_weight_pct"] = approved_weight
                if proposed_weight > 0:
                    capital_scale = approved_weight / proposed_weight
                    approved_capital = alloc_plan.get("proposed_capital_usd", 0.0) * capital_scale
                    decision.result["approved_capital_usd"] = approved_capital
                else:
                    approved_capital = 0.0
                    decision.result["approved_capital_usd"] = 0.0
                    
                if self.portfolio_manager:
                    plan_id = alloc_plan.get("plan_id")
                    if plan_id:
                        if status in ("HUMAN_APPROVED", "APPROVED", "ADJUSTED", "HUMAN_ADJUSTED"):
                            if approved_capital <= 0:
                                self.portfolio_manager.transition_state(plan_id, AllocationStatus.RELEASED)
                            else:
                                proposed_capital = alloc_plan.get("proposed_capital_usd", 0.0)
                                if approved_capital < proposed_capital:
                                    self.portfolio_manager.reduce_reserved_amount(plan_id, approved_capital)

                                self.portfolio_manager.transition_state(plan_id, AllocationStatus.APPROVED)
                                # Simulated immediate execution (for shadow/demo):
                                self.portfolio_manager.transition_state(plan_id, AllocationStatus.EXECUTING)
                                self.portfolio_manager.transition_state(plan_id, AllocationStatus.FILLED)
                        
            elif status in ("HUMAN_REJECTED", "REJECTED", "KILLED", "APPROVAL_TIMEOUT"):
                decision.result["approved_weight_pct"] = 0.0
                decision.result["approved_capital_usd"] = 0.0
                
                if self.portfolio_manager and "allocation_plan" in decision.result:
                    plan_id = decision.result["allocation_plan"].get("plan_id")
                    if plan_id:
                        self.portfolio_manager.transition_state(plan_id, AllocationStatus.RELEASED)

            # Update result with resolution data
            decision.result["status"] = status
            decision.result["decision_source"] = source
            decision.result["proposal_resolved_at"] = time.time()
            decision.result["operator_response_time_ms"] = decision.get_age_ms()
            return decision

    async def expire_stale(self) -> Optional[PendingDecision]:
        """
        Expire a stale decision. Returns it so it can be logged as TIMEOUT.
        """
        async with self._lock:
            if self._pending is None:
                return None
                
            if self._pending.get_age_ms() > self.timeout_s * 1000:
                decision = self._pending
                self._pending = None
                decision.result["status"] = "APPROVAL_TIMEOUT"
                decision.result["decision_source"] = "timeout"
                decision.result["proposal_resolved_at"] = time.time()
                decision.result["operator_response_time_ms"] = decision.get_age_ms()
                
                if self.portfolio_manager and "allocation_plan" in decision.result:
                    plan_id = decision.result["allocation_plan"].get("plan_id")
                    if plan_id:
                        self.portfolio_manager.transition_state(plan_id, AllocationStatus.RELEASED)
                        
                return decision
                
            return None
