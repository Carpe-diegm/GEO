from sqlalchemy import Column, Integer, String, Float, DateTime
from datetime import datetime, timezone
from backend.app.db.base import Base

class ShadowExecutionAudit(Base):
    """
    Institutional Audit Store for Shadow Decisions.
    Captures the 'Why' and 'Context' of every allocator recommendation.
    """
    __tablename__ = "shadow_execution_audit"

    id = Column(Integer, primary_key=True, index=True)
    sequence_id = Column(Integer, index=True, nullable=True)  # Monotonic ordering within a session
    session_id = Column(String, index=True, nullable=True)    # Groups shadow runs together
    proposal_id = Column(String, index=True, nullable=True)   # Phase 21: Time-sortable lineage tracking
    policy_version = Column(String, nullable=True)            # Allocator version that made the decision
    policy_metadata_json = Column(String, nullable=True)      # Phase 22: Immutable configuration snapshot
    intent_id = Column(String, index=True, nullable=True)
    market_symbol = Column(String, index=True, nullable=True)
    
    # Timing
    timestamp = Column(DateTime, index=True)   # Market event/decision time
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc)) # Audit persistence time
    timing_drift = Column(Float)               # Seconds between market_ts and decision_ts
    
    # Context
    regime = Column(String)                    # NORMAL/VOLATILE/STRESSED
    supervisor_state = Column(String)          # HEALTHY/DEGRADED/HALTED
    
    # Ranking & Alpha
    winner_sector = Column(String)             # TELECOM/IT/NONE
    winner_alpha = Column(Float)
    runner_up_alpha = Column(Float)
    alpha_gap = Column(Float)
    confidence_bucket = Column(String)         # LOW/MEDIUM/HIGH
    
    # Portfolio Memory
    telecom_share_pct = Column(Float)
    it_share_pct = Column(Float)
    
    # Operational Status
    # Valid states: FILLED, BLOCKED, SUPPRESSED, KILLED, HEARTBEAT_FREEZE, RATE_LIMITED, ERROR
    # Phase 20E/21 states: PROPOSED, PENDING_APPROVAL, HUMAN_APPROVED, HUMAN_REJECTED, TIMED_OUT, EXPIRED
    decision_status = Column(String, index=True)
    decision_source = Column(String, nullable=True) # human, timeout, system
    
    # Phase 21: Operational Telemetry
    proposal_created_at = Column(Float, nullable=True)
    proposal_resolved_at = Column(Float, nullable=True)
    operator_response_time_ms = Column(Float, nullable=True)
    ingest_latency_ms = Column(Float, nullable=True)
    
    # Phase 23: Weighted Allocation & Capital Intelligence
    portfolio_snapshot_id = Column(String, nullable=True)
    proposed_weight_pct = Column(Float, nullable=True)
    approved_weight_pct = Column(Float, nullable=True)
    capital_allocated = Column(Float, nullable=True)
    allocation_reasoning_json = Column(String, nullable=True)
    scaled_by_invariant = Column(Integer, nullable=True) # Boolean 0/1
    liquidity_constraint_applied = Column(Integer, nullable=True) # Boolean 0/1

    # Full replay fidelity — raw decision payload for future schema evolution
    raw_payload_json = Column(String, nullable=True)
