import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session
from backend.app.models.shadow_execution_audit import ShadowExecutionAudit

logger = logging.getLogger(__name__)

class ShadowLogger:
    """
    Handles Dual Persistence for Shadow Decisions.
    Primary: Database insert
    Parity/Fallback: logs/shadow_audit.log
    
    Session and policy context is stamped on every record for replay fidelity.
    """
    # Update when allocator logic changes
    POLICY_VERSION = "v1.0-20B"

    def __init__(self, db_session: Optional[Session] = None, session_id: str = None):
        import uuid as _uuid
        self.db = db_session
        self.session_id = session_id or str(_uuid.uuid4())[:8]  # Short session tag
        self._sequence = 0  # Monotonic sequence within this session

        # Parity File Logging
        self.audit_logger = logging.getLogger("shadow_audit_parity")
        if not self.audit_logger.handlers:
            import os
            os.makedirs("logs", exist_ok=True)
            ah = logging.FileHandler("logs/shadow_audit.log")
            ah.setFormatter(logging.Formatter('%(asctime)s - %(message)s'))
            self.audit_logger.addHandler(ah)
            self.audit_logger.setLevel(logging.INFO)

    def persist(self, decision_data: dict):
        """
        Executes dual persistence. Logging failure must never block operation.
        """
        # Stamp session context onto every record
        self._sequence += 1
        decision_data["sequence_id"] = self._sequence
        decision_data["session_id"] = self.session_id
        decision_data["policy_version"] = decision_data.get("policy_version", self.POLICY_VERSION)

        # 1. Parity File Log (Always first)
        try:
            self._write_to_file(decision_data)
        except Exception as e:
            logger.error(f"SHADOW_LOGGER: File parity log failed: {str(e)}")

        # 2. Primary DB Insert
        if self.db:
            try:
                self._write_to_db(decision_data)
            except Exception as e:
                logger.error(f"SHADOW_LOGGER: DB primary insert failed: {str(e)}")
        else:
            logger.debug("SHADOW_LOGGER: No DB session provided, skipping DB insert.")

    def _write_to_file(self, data: dict):
        log_line = (
            f"Seq={data.get('sequence_id')} | Sess={data.get('session_id')} | "
            f"PropId={data.get('proposal_id')} | Intent={data.get('intent_id')} | Sym={data.get('market_symbol')} | "
            f"Winner={data.get('winner')} | Alpha={data.get('winner_alpha', 0.0):.2f} | "
            f"Gap={data.get('alpha_gap', 0.0):.2f} | Regime={data.get('regime_state')} | "
            f"Status={data.get('status')} | Src={data.get('decision_source')} | "
            f"Drift={data.get('timing_drift', 0.0):.4f}s | "
            f"OpTimeMs={data.get('operator_response_time_ms', 0.0):.1f} | "
            f"IngestMs={data.get('ingest_latency_ms', 0.0):.1f} | "
            f"Policy={data.get('policy_version')} | "
            f"PolicyMeta={json.dumps(data.get('policy_metadata', {}))}"
        )
        self.audit_logger.info(log_line)

    def _write_to_db(self, data: dict):
        audit_entry = ShadowExecutionAudit(
            sequence_id=data.get("sequence_id"),
            session_id=data.get("session_id"),
            proposal_id=data.get("proposal_id"),
            policy_version=data.get("policy_version"),
            policy_metadata_json=json.dumps(data.get("policy_metadata", {})),
            intent_id=str(data.get("intent_id")),
            market_symbol=data.get("market_symbol"),
            timestamp=datetime.fromtimestamp(data.get("timestamp", 0.0), tz=timezone.utc),
            regime=data.get("regime_state"),
            supervisor_state=str(data.get("supervisor_state")),
            winner_sector=data.get("winner"),
            winner_alpha=data.get("winner_alpha"),
            runner_up_alpha=data.get("runner_up_alpha"),
            alpha_gap=data.get("alpha_gap"),
            confidence_bucket=data.get("confidence_bucket"),
            telecom_share_pct=data.get("telecom_share_pct"),
            it_share_pct=data.get("it_share_pct"),
            decision_status=data.get("status"),
            decision_source=data.get("decision_source"),
            timing_drift=data.get("timing_drift"),
            proposal_created_at=data.get("proposal_created_at"),
            proposal_resolved_at=data.get("proposal_resolved_at"),
            operator_response_time_ms=data.get("operator_response_time_ms"),
            ingest_latency_ms=data.get("ingest_latency_ms"),
            
            # Phase 23 fields (if allocation_plan is present in data)
            portfolio_snapshot_id=data.get("allocation_plan", {}).get("portfolio_snapshot_id"),
            proposed_weight_pct=data.get("allocation_plan", {}).get("proposed_weight_pct"),
            approved_weight_pct=data.get("approved_weight_pct"),
            capital_allocated=data.get("approved_capital_usd"),
            allocation_reasoning_json=json.dumps(data.get("allocation_plan", {}).get("allocation_reasoning", {})),
            scaled_by_invariant=int(data.get("allocation_plan", {}).get("scaled_by_invariant", False)),
            liquidity_constraint_applied=int(data.get("allocation_plan", {}).get("liquidity_constraint_applied", False)),

            raw_payload_json=json.dumps({
                k: str(v) for k, v in data.items()
                if k not in ("raw_payload_json",)
            })
        )
        self.db.add(audit_entry)
        self.db.commit()
