import pytest
import uuid
from typing import Dict, Any

from backend.app.core.execution.event_store import EventEnvelope, EVENT_CATEGORY_TELEMETRY, EVENT_CATEGORY_GOVERNANCE, GENESIS_HASH
from backend.app.core.operational.operational_events import TelemetryReductionWindow, GovernanceIntent, GovernanceAction
from backend.app.core.operational.operational_slo_aggregates import ReplayLagBudgetAggregate
from backend.app.core.operational.slo_projection import SLOProjection, SLOReadModel
from backend.app.core.operational.operational_policy_engine import OperationalPolicyEngine
from backend.app.core.operational.autonomous_actions import AutonomousActionExecutor

def test_telemetry_reduction_window_serialization():
    window = TelemetryReductionWindow(
        window_start="2026-05-22T10:00:00Z",
        window_end="2026-05-22T10:01:00Z",
        metric_type="REPLAY_LAG",
        aggregate_count=100,
        p50=120.0,
        p95=600.0,
        max_value=850.0,
        drift=0.0,
        anomaly_flags=["HIGH_P95"]
    )
    
    data = window.to_dict()
    assert data["p95"] == 600.0
    
    restored = TelemetryReductionWindow.from_dict(data)
    assert restored.anomaly_flags == ["HIGH_P95"]

def test_replay_lag_budget_aggregate():
    aggregate = ReplayLagBudgetAggregate(aggregate_id="lag_monitor_1", total_budget_ms=1000.0)
    
    # Event 1: Normal lag, no breach
    window1 = TelemetryReductionWindow("t1", "t2", "REPLAY_LAG", 100, 50.0, 100.0, 200.0, 0.0, [])
    env1 = EventEnvelope(
        event_id=str(uuid.uuid4()),
        aggregate_type="SLO_AGGREGATE",
        aggregate_id="lag_monitor_1",
        event_version=1,
        event_type="TelemetryReductionWindow",
        event_category=EVENT_CATEGORY_TELEMETRY,
        event_payload=window1.to_dict(),
        previous_event_hash=GENESIS_HASH,
        occurred_at="2026-05-22T10:01:00Z"
    )
    
    aggregate.apply(env1)
    assert aggregate.remaining_budget() == 1000.0
    assert not aggregate.is_breached
    
    # Event 2: High lag, consumes budget
    window2 = TelemetryReductionWindow("t2", "t3", "REPLAY_LAG", 100, 300.0, 600.0, 800.0, 0.0, [])
    env2 = EventEnvelope(
        event_id=str(uuid.uuid4()),
        aggregate_type="SLO_AGGREGATE",
        aggregate_id="lag_monitor_1",
        event_version=2,
        event_type="TelemetryReductionWindow",
        event_category=EVENT_CATEGORY_TELEMETRY,
        event_payload=window2.to_dict(),
        previous_event_hash=env1.event_hash,
        occurred_at="2026-05-22T10:02:00Z"
    )
    
    aggregate.apply(env2)
    assert aggregate.remaining_budget() == 400.0
    assert not aggregate.is_breached

    # Event 3: High lag, breaches budget
    window3 = TelemetryReductionWindow("t3", "t4", "REPLAY_LAG", 100, 300.0, 600.0, 800.0, 0.0, [])
    env3 = EventEnvelope(
        event_id=str(uuid.uuid4()),
        aggregate_type="SLO_AGGREGATE",
        aggregate_id="lag_monitor_1",
        event_version=3,
        event_type="TelemetryReductionWindow",
        event_category=EVENT_CATEGORY_TELEMETRY,
        event_payload=window3.to_dict(),
        previous_event_hash=env2.event_hash,
        occurred_at="2026-05-22T10:03:00Z"
    )
    
    aggregate.apply(env3)
    assert aggregate.remaining_budget() == 0.0
    assert aggregate.is_breached

def test_slo_projection_and_policy_engine():
    projection = SLOProjection("Dashboard1")
    engine = OperationalPolicyEngine()
    
    window = TelemetryReductionWindow("t1", "t2", "REPLAY_LAG", 100, 300.0, 6000.0, 8000.0, 0.0, [])
    env = EventEnvelope(
        event_id=str(uuid.uuid4()),
        aggregate_type="SLO_AGGREGATE",
        aggregate_id="lag_monitor_1",
        event_version=1,
        event_type="TelemetryReductionWindow",
        event_category=EVENT_CATEGORY_TELEMETRY,
        event_payload=window.to_dict(),
        previous_event_hash=GENESIS_HASH,
        occurred_at="2026-05-22T10:01:00Z"
    )
    
    projection.handle_event(env, 100)
    read_model = projection.get_read_model()
    
    assert read_model.current_lag_p95 == 6000.0
    
    intents = engine.run_all_policies(read_model, "worker_1")
    assert len(intents) == 1
    assert intents[0].intent_type == "ThrottlingRecommended"
    assert intents[0].target_aggregate_id == "worker_1"

def test_autonomous_action_executor():
    executor = AutonomousActionExecutor(event_store=None)
    
    intent = GovernanceIntent(
        intent_type="WorkerDrainProposed",
        target_aggregate_id="worker_2",
        policy_name="WorkerInstabilityQuarantinePolicy",
        reason="Test",
        parameters={"quarantine_duration_sec": 300}
    )
    
    intent_env = EventEnvelope(
        event_id=str(uuid.uuid4()),
        aggregate_type="WORKER",
        aggregate_id="worker_2",
        event_version=1,
        event_type="GovernanceIntent",
        event_category=EVENT_CATEGORY_GOVERNANCE,
        event_payload=intent.to_dict(),
        previous_event_hash=GENESIS_HASH,
        occurred_at="2026-05-22T10:01:00Z"
    )
    
    action = executor.execute_intent(intent_env)
    assert action is not None
    assert action.action_type == "WorkerDrained"
    assert action.target_aggregate_id == "worker_2"
    assert action.intent_causation_id == intent_env.event_id
    assert action.applied_parameters["quarantine_duration_sec"] == 300
