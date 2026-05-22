import pytest
import time
import uuid
from backend.app.models.lifecycle import AllocationStatus, BrokerOrderStatus
from backend.app.models.allocation import AllocationPlan, ExecutionDecision
from backend.app.core.execution.broker_adapter import (
    OrderIntent,
    ExecutionReport,
    PaperBrokerAdapterV2,
    ZerodhaBrokerAdapter,
    ORDER_INTENT_SCHEMA_VERSION,
    EXECUTION_REPORT_SCHEMA_VERSION
)
from backend.app.core.execution.execution_lineage import (
    ExecutionLineage,
    EXECUTION_LINEAGE_SCHEMA_VERSION
)
from backend.app.core.execution.execution_state_machine import (
    ExecutionLifecycleState,
    ExecutionStateMachine,
    VALID_TRANSITIONS
)
from backend.app.core.execution.execution_journal import (
    JournalEntry,
    ExecutionJournal
)
from backend.app.core.execution.reconciliation_engine import (
    ReconciliationResult,
    ReconciliationEngine,
    RECONCILIATION_SCHEMA_VERSION
)
from backend.app.core.execution.execution_telemetry import (
    ExecutionTelemetryEvent,
    ExecutionTelemetryTracker,
    EXECUTION_TELEMETRY_SCHEMA_VERSION
)
from backend.app.adapters.zerodha.client import ZerodhaClient

def test_lifecycle_enums():
    """Verify expanded lifecycle states and broker status enums."""
    assert AllocationStatus.CANCELLED.value == "CANCELLED"
    assert AllocationStatus.REJECTED.value == "REJECTED"
    assert BrokerOrderStatus.PENDING.value == "PENDING"
    assert BrokerOrderStatus.FILLED.value == "FILLED"

def test_broker_adapter_contracts_and_serialization():
    """Verify frozen contracts and schema-versioned serialization roundtrips."""
    intent = OrderIntent(
        execution_request_id="req_123",
        allocation_plan_id="plan_123",
        execution_session_id="sess_123",
        idempotency_key="ik_123",
        symbol="RELIANCE",
        side="BUY",
        qty=10,
        order_type="LIMIT",
        limit_price=2450.5,
        time_in_force="DAY"
    )
    
    # Verify frozenness
    with pytest.raises(AttributeError):
        intent.qty = 20 # type: ignore
        
    intent_dict = intent.to_dict()
    assert intent_dict["schema_version"] == ORDER_INTENT_SCHEMA_VERSION
    assert intent_dict["symbol"] == "RELIANCE"
    
    intent_recovered = OrderIntent.from_dict(intent_dict)
    assert intent_recovered.execution_request_id == "req_123"
    assert intent_recovered.limit_price == 2450.5
    
    report = ExecutionReport(
        execution_report_id="er_123",
        execution_request_id="req_123",
        execution_session_id="sess_123",
        broker_order_id="bo_123",
        broker_status=BrokerOrderStatus.FILLED,
        filled_qty=10,
        remaining_qty=0,
        avg_fill_price=2452.0,
        reported_at=time.time(),
        broker_latency_ms=45.2,
        exchange_execution_id="ee_123",
        broker_event_sequence=1
    )
    
    # Verify frozenness
    with pytest.raises(AttributeError):
        report.filled_qty = 5 # type: ignore
        
    report_dict = report.to_dict()
    assert report_dict["schema_version"] == EXECUTION_REPORT_SCHEMA_VERSION
    assert report_dict["broker_status"] == "FILLED"
    
    report_recovered = ExecutionReport.from_dict(report_dict)
    assert report_recovered.broker_status == BrokerOrderStatus.FILLED
    assert report_recovered.avg_fill_price == 2452.0

def test_paper_broker_adapter_v2():
    """Verify PaperBrokerAdapterV2 handles fills, slippage, and cancels properly."""
    adapter = PaperBrokerAdapterV2(base_latency_ms=10.0, default_price=150.0)
    intent = OrderIntent(
        execution_request_id="req_456",
        allocation_plan_id="plan_456",
        execution_session_id="sess_456",
        idempotency_key="ik_456",
        symbol="INFY",
        side="BUY",
        qty=100,
        order_type="MARKET"
    )
    
    report = adapter.submit_order(intent)
    assert report.broker_status == BrokerOrderStatus.FILLED
    assert report.filled_qty == 100
    assert report.remaining_qty == 0
    assert report.avg_fill_price > 150.0 # BUY market has simulated slippage
    assert report.broker_latency_ms >= 10.0
    
    # Query check
    queried = adapter.query_order(report.broker_order_id)
    assert queried.broker_order_id == report.broker_order_id
    
    # Cancel of filled order returns same filled report
    cancelled = adapter.cancel_order(report.broker_order_id)
    assert cancelled.broker_status == BrokerOrderStatus.FILLED

def test_zerodha_broker_adapter():
    """Verify ZerodhaBrokerAdapter integrates with ZerodhaClient and maps responses."""
    client = ZerodhaClient(api_key="key", access_token="token")
    adapter = ZerodhaBrokerAdapter(client=client)
    
    intent = OrderIntent(
        execution_request_id="req_789",
        allocation_plan_id="plan_789",
        execution_session_id="sess_789",
        idempotency_key="ik_789",
        symbol="TCS",
        side="BUY",
        qty=50,
        order_type="LIMIT",
        limit_price=3200.0
    )
    
    report = adapter.submit_order(intent)
    assert report.broker_status == BrokerOrderStatus.FILLED
    assert report.filled_qty == 50
    assert report.avg_fill_price == 3200.0
    assert report.broker_latency_ms > 0
    assert report.exchange_execution_id is not None
    
    # Mocking cancel
    cancelled = adapter.cancel_order(report.broker_order_id)
    assert cancelled.broker_status == BrokerOrderStatus.CANCELLED

def test_execution_lineage():
    """Verify execution lineage tracks IDs across components."""
    lineage = ExecutionLineage(
        allocation_plan_id="plan_abc",
        execution_request_id="req_abc",
        broker_order_id="bo_abc",
        execution_report_ids=["er_1", "er_2"],
        reconciliation_id="rec_abc"
    )
    
    ldict = lineage.to_dict()
    assert ldict["schema_version"] == EXECUTION_LINEAGE_SCHEMA_VERSION
    assert ldict["execution_report_ids"] == ["er_1", "er_2"]
    
    recovered = ExecutionLineage.from_dict(ldict)
    assert recovered.allocation_plan_id == "plan_abc"
    assert recovered.reconciliation_id == "rec_abc"

def test_state_machine_strict_transitions():
    """Verify state machine legal paths and terminal/failed path release behavior."""
    sm = ExecutionStateMachine(allocation_plan_id="plan_sm")
    assert sm.current_state == ExecutionLifecycleState.RESERVED
    
    # Legal first step
    sm.transition(ExecutionLifecycleState.APPROVED)
    assert sm.current_state == ExecutionLifecycleState.APPROVED
    
    # Illegal transition: APPROVED -> FILLED directly should fail
    with pytest.raises(ValueError):
        sm.transition(ExecutionLifecycleState.FILLED)
        
    # Legal execution path
    sm.transition(ExecutionLifecycleState.EXECUTING)
    sm.transition(ExecutionLifecycleState.ACKNOWLEDGED)
    sm.transition(ExecutionLifecycleState.PARTIALLY_FILLED)
    sm.transition(ExecutionLifecycleState.FILLED)
    
    # FILLED is terminal state. No transitions allowed out of FILLED
    with pytest.raises(ValueError):
        sm.transition(ExecutionLifecycleState.RELEASED)
        
    # Verify failed state paths transition to RELEASED
    sm_failed = ExecutionStateMachine(initial_state=ExecutionLifecycleState.RESERVED)
    sm_failed.transition(ExecutionLifecycleState.APPROVED)
    sm_failed.transition(ExecutionLifecycleState.CANCELLED)
    assert sm_failed.transition(ExecutionLifecycleState.RELEASED)
    
    # Serialization
    sm_dict = sm_failed.to_dict()
    assert sm_dict["current_state"] == "RELEASED"
    assert len(sm_dict["transition_history"]) == 3
    
    sm_recovered = ExecutionStateMachine.from_dict(sm_dict)
    assert sm_recovered.current_state == ExecutionLifecycleState.RELEASED
    assert len(sm_recovered.transition_history) == 3

def test_execution_journal_and_deduplication():
    """Verify append-only journal and key-based idempotency guarantees."""
    journal = ExecutionJournal()
    
    payload_intent = {
        "execution_request_id": "req_1",
        "idempotency_key": "ik_unique_1",
        "symbol": "SBIN"
    }
    
    # Write initial intent
    entry1 = journal.write_entry("SUBMIT_REQUEST", payload_intent)
    assert entry1.event_type == "SUBMIT_REQUEST"
    assert journal.is_duplicate_intent_key("ik_unique_1")
    
    # Double submit must raise ValueError
    with pytest.raises(ValueError):
        journal.write_entry("SUBMIT_REQUEST", payload_intent)
        
    payload_report = {
        "execution_report_id": "er_1",
        "exchange_execution_id": "exec_unique_1",
        "broker_order_id": "bo_1"
    }
    
    # Write initial callback
    entry2 = journal.write_entry("BROKER_CALLBACK", payload_report)
    assert entry2.event_type == "BROKER_CALLBACK"
    assert journal.is_duplicate_execution_id("exec_unique_1")
    
    # Duplicate callback must raise ValueError
    with pytest.raises(ValueError):
        journal.write_entry("BROKER_CALLBACK", payload_report)
        
    # Confirm append-only storage list length
    assert len(journal.entries) == 2

def test_reconciliation_engine():
    """Verify exact, partial, cancelled, and rejected fill reconciliation & lifecycle transitions."""
    plan = AllocationPlan(
        intent_id="intent_rec",
        symbol="HDFC",
        sector="FINANCE",
        proposed_weight_pct=0.05,
        proposed_capital_usd=1000.0,
        portfolio_snapshot_id="snap_1",
        allocator_version="1.0",
        risk_budget_pct=0.02,
        normalized_confidence=0.8,
        allocation_reasoning={"alpha": 0.5},
        liquidity_constraint_applied=False,
        scaled_by_invariant=False,
        plan_id="plan_rec"
    )
    
    decision = ExecutionDecision(
        allocation_plan_id="plan_rec",
        status=AllocationStatus.APPROVED,
        decision_source="system",
        approved_weight_pct=0.05,
        approved_capital_usd=1000.0
    )
    
    engine = ReconciliationEngine()
    
    # Test case 1: Exact Fill
    sm = ExecutionStateMachine(initial_state=ExecutionLifecycleState.EXECUTING, allocation_plan_id="plan_rec")
    reports_exact = [
        ExecutionReport(
            execution_report_id="er_1",
            execution_request_id="req_rec",
            execution_session_id="sess_rec",
            broker_order_id="bo_rec",
            broker_status=BrokerOrderStatus.FILLED,
            filled_qty=10,
            remaining_qty=0,
            avg_fill_price=100.0,
            reported_at=time.time(),
            broker_latency_ms=12.0
        )
    ]
    
    result_exact = engine.reconcile(
        allocation_plan=plan,
        execution_decision=decision,
        expected_qty=10,
        reports=reports_exact,
        state_machine=sm,
        expected_price=100.0,
        side="BUY"
    )
    
    assert result_exact.reconciliation_state == "EXACT_FILL"
    assert result_exact.filled_qty == 10
    assert result_exact.slippage_bps == 0.0
    assert result_exact.capital_variance_usd == 0.0 # 1000 - 10*100
    assert sm.current_state == ExecutionLifecycleState.FILLED
    
    # Test case 2: Partial Fill
    sm_partial = ExecutionStateMachine(initial_state=ExecutionLifecycleState.EXECUTING, allocation_plan_id="plan_rec")
    reports_partial = [
        ExecutionReport(
            execution_report_id="er_2",
            execution_request_id="req_rec",
            execution_session_id="sess_rec",
            broker_order_id="bo_rec",
            broker_status=BrokerOrderStatus.PARTIAL,
            filled_qty=4,
            remaining_qty=6,
            avg_fill_price=102.0,
            reported_at=time.time(),
            broker_latency_ms=15.0
        )
    ]
    
    result_partial = engine.reconcile(
        allocation_plan=plan,
        execution_decision=decision,
        expected_qty=10,
        reports=reports_partial,
        state_machine=sm_partial,
        expected_price=100.0,
        side="BUY"
    )
    
    assert result_partial.reconciliation_state == "PARTIAL_FILL"
    assert result_partial.filled_qty == 4
    assert result_partial.slippage_bps == 200.0 # ((102 - 100)/100)*10,000
    assert sm_partial.current_state == ExecutionLifecycleState.PARTIALLY_FILLED
    
    # Test case 3: Rejection
    sm_rejected = ExecutionStateMachine(initial_state=ExecutionLifecycleState.EXECUTING, allocation_plan_id="plan_rec")
    reports_rejected = [
        ExecutionReport(
            execution_report_id="er_3",
            execution_request_id="req_rec",
            execution_session_id="sess_rec",
            broker_order_id="bo_rec",
            broker_status=BrokerOrderStatus.REJECTED,
            filled_qty=0,
            remaining_qty=10,
            avg_fill_price=0.0,
            reported_at=time.time(),
            broker_latency_ms=5.0,
            reject_reason="Insufficient balance"
        )
    ]
    
    result_rejected = engine.reconcile(
        allocation_plan=plan,
        execution_decision=decision,
        expected_qty=10,
        reports=reports_rejected,
        state_machine=sm_rejected,
        expected_price=100.0,
        side="BUY"
    )
    
    assert result_rejected.reconciliation_state == "REJECTED"
    assert sm_rejected.current_state == ExecutionLifecycleState.RELEASED # Exits to RELEASED automatically

def test_execution_telemetry_tracker():
    """Verify telemetry collects correct stats and creates valid payloads."""
    tracker = ExecutionTelemetryTracker()
    
    e1 = ExecutionTelemetryEvent(
        timestamp=time.time(),
        symbol="RELIANCE",
        side="BUY",
        expected_qty=10,
        filled_qty=10,
        avg_fill_price=2400.0,
        slippage_bps=15.5,
        broker_latency_ms=45.0,
        reconciliation_state="EXACT_FILL",
        execution_lifecycle_state="FILLED"
    )
    
    e2 = ExecutionTelemetryEvent(
        timestamp=time.time(),
        symbol="TCS",
        side="SELL",
        expected_qty=50,
        filled_qty=50,
        avg_fill_price=3200.0,
        slippage_bps=5.0,
        broker_latency_ms=25.0,
        reconciliation_state="EXACT_FILL",
        execution_lifecycle_state="FILLED"
    )
    
    tracker.record_event(e1)
    tracker.record_event(e2)
    
    # Verify statistics calculation
    slip_sum = tracker.get_slippage_summary()
    assert slip_sum["avg_slippage_bps"] == 10.25 # (15.5 + 5) / 2
    assert slip_sum["max_slippage_bps"] == 15.5
    
    lat_sum = tracker.get_latency_summary()
    assert lat_sum["avg_latency_ms"] == 35.0 # (45 + 25) / 2
    assert lat_sum["max_latency_ms"] == 45.0
    
    fill_sum = tracker.get_fill_quality_summary()
    assert fill_sum["global_fill_ratio_pct"] == 100.0
    assert fill_sum["state_distribution"]["EXACT_FILL"] == 2
    
    # Verify dashboard payload structure
    payload = tracker.to_dashboard_payload()
    assert payload["schema_version"] == EXECUTION_TELEMETRY_SCHEMA_VERSION
    assert payload["event_count"] == 2
    assert len(payload["recent_events"]) == 2
