import time
import uuid
from dataclasses import dataclass, asdict
from typing import List, Optional, Tuple
from backend.app.models.lifecycle import BrokerOrderStatus
from backend.app.models.allocation import AllocationPlan, ExecutionDecision
from backend.app.core.execution.broker_adapter import ExecutionReport
from backend.app.core.execution.execution_state_machine import ExecutionStateMachine, ExecutionLifecycleState
from backend.app.core.execution.event_store import (
    EventEnvelope,
    build_event,
    AGGREGATE_TYPE_EXECUTION,
    EVENT_CATEGORY_DOMAIN,
    GENESIS_HASH,
)

RECONCILIATION_SCHEMA_VERSION = "reconciliation_v1"

@dataclass(frozen=True)
class ReconciliationResult:
    reconciliation_id: str
    allocation_plan_id: str
    execution_request_id: str
    execution_session_id: str
    expected_qty: int
    filled_qty: int
    remaining_qty: int
    expected_capital_usd: float
    realized_capital_usd: float
    capital_variance_usd: float
    slippage_bps: float
    fill_ratio_pct: float
    reconciliation_state: str  # EXACT_FILL / PARTIAL_FILL / OVERFILL / NO_FILL / CANCELLED / REJECTED
    reconciled_at: float

    def to_dict(self) -> dict:
        d = asdict(self)
        d["schema_version"] = RECONCILIATION_SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "ReconciliationResult":
        data_copy = data.copy()
        data_copy.pop("schema_version", None)
        return cls(**data_copy)

class ReconciliationEngine:
    """
    Sole authority for all post-execution lifecycle transitions.
    Reconciles expected execution parameters against actual broker execution reports.
    """
    def __init__(self):
        pass

    def reconcile(
        self,
        allocation_plan: AllocationPlan,
        execution_decision: ExecutionDecision,
        expected_qty: int,
        reports: List[ExecutionReport],
        state_machine: ExecutionStateMachine,
        expected_price: float,
        side: str = "BUY",
        # Phase 26: optional event store parameters for durable event emission
        aggregate_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
        event_store=None,
    ) -> Tuple["ReconciliationResult", List[EventEnvelope]]:
        """
        Performs deterministic reconciliation of a plan and its reports.
        Transitions the state_machine to the authoritative post-execution lifecycle state.

        Phase 26: also returns a list of EventEnvelopes (ReconciliationCompleted domain
        events) that the caller should persist to the EventStore to complete the
        event-sourced record. If event_store + aggregate_id are provided, events
        are persisted automatically.
        """
        if not reports:
            # No reports received yet
            filled_qty = 0
            remaining_qty = expected_qty
            realized_capital_usd = 0.0
            slippage_bps = 0.0
            fill_ratio_pct = 0.0
            recon_state = "NO_FILL"
        else:
            # Accumulate all broker event reports
            filled_qty = sum(r.filled_qty for r in reports)
            remaining_qty = max(0, expected_qty - filled_qty)
            realized_capital_usd = sum(r.filled_qty * r.avg_fill_price for r in reports)
            
            fill_ratio_pct = (filled_qty / expected_qty) * 100.0 if expected_qty > 0 else 0.0
            
            # Slippage calculation
            if filled_qty > 0:
                avg_realized_price = realized_capital_usd / filled_qty
                if expected_price > 0:
                    if side.upper() == "BUY":
                        slippage_bps = ((avg_realized_price - expected_price) / expected_price) * 10_000
                    else:
                        slippage_bps = ((expected_price - avg_realized_price) / expected_price) * 10_000
                else:
                    slippage_bps = 0.0
            else:
                slippage_bps = 0.0

            # Determine the reconciliation outcome state
            any_rejected = any(r.broker_status == BrokerOrderStatus.REJECTED for r in reports)
            any_cancelled = any(r.broker_status == BrokerOrderStatus.CANCELLED for r in reports)

            if any_rejected:
                recon_state = "REJECTED"
            elif any_cancelled:
                recon_state = "CANCELLED"
            elif filled_qty == 0:
                recon_state = "NO_FILL"
            elif filled_qty == expected_qty:
                recon_state = "EXACT_FILL"
            elif filled_qty > expected_qty:
                recon_state = "OVERFILL"
            else:
                recon_state = "PARTIAL_FILL"

        expected_capital = execution_decision.approved_capital_usd if execution_decision else allocation_plan.proposed_capital_usd
        capital_variance = expected_capital - realized_capital_usd

        # Reference execution request & session IDs from reports or fallback
        exec_req_id = reports[0].execution_request_id if reports else "UNKNOWN_REQ"
        exec_sess_id = reports[0].execution_session_id if reports else "UNKNOWN_SESS"

        # AUTHORITATIVE LIFECYCLE TRANSITIONS
        # Transitions: ACKNOWLEDGED -> PARTIALLY_FILLED -> FILLED -> CANCELLED -> REJECTED -> RELEASED
        if reports:
            # Let's check status transitions
            latest_status = reports[-1].broker_status

            if state_machine.current_state == ExecutionLifecycleState.EXECUTING:
                # Transition into ACKNOWLEDGED if order acknowledged by broker
                if latest_status in [BrokerOrderStatus.PENDING, BrokerOrderStatus.PARTIAL, BrokerOrderStatus.FILLED]:
                    state_machine.transition(ExecutionLifecycleState.ACKNOWLEDGED)

            # Apply final execution outcome states
            if recon_state == "REJECTED":
                if state_machine.current_state != ExecutionLifecycleState.REJECTED:
                    # Transition ACKNOWLEDGED/EXECUTING -> REJECTED
                    if state_machine.current_state in [ExecutionLifecycleState.EXECUTING, ExecutionLifecycleState.ACKNOWLEDGED]:
                        state_machine.transition(ExecutionLifecycleState.REJECTED)
                    state_machine.transition(ExecutionLifecycleState.RELEASED)
            elif recon_state == "CANCELLED":
                if state_machine.current_state != ExecutionLifecycleState.CANCELLED:
                    if state_machine.current_state in [ExecutionLifecycleState.EXECUTING, ExecutionLifecycleState.ACKNOWLEDGED, ExecutionLifecycleState.PARTIALLY_FILLED]:
                        state_machine.transition(ExecutionLifecycleState.CANCELLED)
                    state_machine.transition(ExecutionLifecycleState.RELEASED)
            elif recon_state == "EXACT_FILL" or recon_state == "OVERFILL":
                if state_machine.current_state in [ExecutionLifecycleState.ACKNOWLEDGED, ExecutionLifecycleState.PARTIALLY_FILLED]:
                    state_machine.transition(ExecutionLifecycleState.FILLED)
            elif recon_state == "PARTIAL_FILL":
                if state_machine.current_state == ExecutionLifecycleState.ACKNOWLEDGED:
                    state_machine.transition(ExecutionLifecycleState.PARTIALLY_FILLED)
                # Keep PARTIALLY_FILLED state until CANCELLED or FILLED (terminal)

        result = ReconciliationResult(
            reconciliation_id=f"REC_{uuid.uuid4().hex[:8]}",
            allocation_plan_id=allocation_plan.plan_id,
            execution_request_id=exec_req_id,
            execution_session_id=exec_sess_id,
            expected_qty=expected_qty,
            filled_qty=filled_qty,
            remaining_qty=remaining_qty,
            expected_capital_usd=round(expected_capital, 4),
            realized_capital_usd=round(realized_capital_usd, 4),
            capital_variance_usd=round(capital_variance, 4),
            slippage_bps=round(slippage_bps, 4),
            fill_ratio_pct=round(fill_ratio_pct, 4),
            reconciliation_state=recon_state,
            reconciled_at=time.time()
        )

        # Phase 26: emit ReconciliationCompleted domain event
        emitted_events: List[EventEnvelope] = []
        if aggregate_id:
            _event_store = event_store
            prev_hash = (
                _event_store.get_latest_event_hash(aggregate_id)
                if _event_store else GENESIS_HASH
            )
            next_ver = (
                _event_store.get_latest_version(aggregate_id) + 1
                if _event_store else 1
            )
            corr = correlation_id or str(uuid.uuid4())
            recon_event = build_event(
                event_type="ReconciliationCompleted",
                event_category=EVENT_CATEGORY_DOMAIN,
                aggregate_type=AGGREGATE_TYPE_EXECUTION,
                aggregate_id=aggregate_id,
                event_version=next_ver,
                payload=result.to_dict(),
                previous_event_hash=prev_hash,
                correlation_id=corr,
                causation_id=str(uuid.uuid4()),
                schema_version=RECONCILIATION_SCHEMA_VERSION,
                idempotency_key=f"recon_{result.reconciliation_id}",
            )
            emitted_events.append(recon_event)
            if _event_store:
                _event_store.save_events(aggregate_id, [recon_event])

        return result, emitted_events
