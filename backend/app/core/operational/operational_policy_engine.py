import logging
import uuid
from typing import List

from backend.app.core.operational.operational_events import GovernanceIntent
from backend.app.core.operational.slo_projection import SLOReadModel
from backend.app.core.execution.event_store import EventEnvelope, EVENT_CATEGORY_GOVERNANCE

logger = logging.getLogger(__name__)

class OperationalPolicyEngine:
    """
    Evaluates operational policies against SLO Read Models and aggregates.
    Emits GovernanceIntent events (Rule 14.2) without directly executing the actions.
    """

    def evaluate_lag_policy(self, read_model: SLOReadModel, target_aggregate_id: str) -> List[GovernanceIntent]:
        intents = []
        # If P95 lag exceeds 5000ms, recommend throttling
        if read_model.current_lag_p95 > 5000.0:
            logger.info(f"Policy evaluation: Replay lag {read_model.current_lag_p95}ms > 5000ms threshold.")
            intents.append(
                GovernanceIntent(
                    intent_type="ThrottlingRecommended",
                    target_aggregate_id=target_aggregate_id,
                    policy_name="LagThresholdThrottlingPolicy",
                    reason=f"P95 lag {read_model.current_lag_p95}ms exceeded 5000ms",
                    parameters={"throttle_ms": 100}
                )
            )
        return intents

    def evaluate_churn_policy(self, read_model: SLOReadModel, target_aggregate_id: str) -> List[GovernanceIntent]:
        intents = []
        # If worker churn > 5, recommend worker drain or freeze
        if read_model.worker_churn_count > 5:
            logger.info(f"Policy evaluation: Worker churn {read_model.worker_churn_count} > 5 threshold.")
            intents.append(
                GovernanceIntent(
                    intent_type="WorkerDrainProposed",
                    target_aggregate_id=target_aggregate_id,
                    policy_name="WorkerInstabilityQuarantinePolicy",
                    reason=f"High worker churn count: {read_model.worker_churn_count}",
                    parameters={"quarantine_duration_sec": 300}
                )
            )
        return intents

    def run_all_policies(self, read_model: SLOReadModel, target_aggregate_id: str) -> List[GovernanceIntent]:
        intents = []
        intents.extend(self.evaluate_lag_policy(read_model, target_aggregate_id))
        intents.extend(self.evaluate_churn_policy(read_model, target_aggregate_id))
        return intents
