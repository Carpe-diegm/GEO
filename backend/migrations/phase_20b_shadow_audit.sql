-- Phase 20B: Shadow Execution Audit Table
-- Provides institutional memory for shadow decisions

CREATE TABLE IF NOT EXISTS shadow_execution_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sequence_id INTEGER,          -- Monotonic ordering within a session
    session_id TEXT,              -- Groups shadow runs together
    proposal_id TEXT,             -- Phase 21: Time-sortable lineage tracking
    policy_version TEXT,          -- Allocator version that produced this decision
    policy_metadata_json TEXT,    -- Phase 22: Immutable configuration snapshot
    intent_id TEXT,
    market_symbol TEXT,
    timestamp DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    timing_drift REAL,
    regime TEXT,
    supervisor_state TEXT,
    winner_sector TEXT,
    winner_alpha REAL,
    runner_up_alpha REAL,
    alpha_gap REAL,
    confidence_bucket TEXT,
    telecom_share_pct REAL,
    it_share_pct REAL,
    decision_status TEXT,
    decision_source TEXT,
    proposal_created_at REAL,
    proposal_resolved_at REAL,
    operator_response_time_ms REAL,
    ingest_latency_ms REAL,
    raw_payload_json TEXT         -- Full payload for future schema evolution / replay fidelity
);

CREATE INDEX IF NOT EXISTS idx_shadow_audit_timestamp ON shadow_execution_audit(timestamp);
CREATE INDEX IF NOT EXISTS idx_shadow_audit_intent_id ON shadow_execution_audit(intent_id);
CREATE INDEX IF NOT EXISTS idx_shadow_audit_status ON shadow_execution_audit(decision_status);
CREATE INDEX IF NOT EXISTS idx_shadow_audit_session ON shadow_execution_audit(session_id);
CREATE INDEX IF NOT EXISTS idx_shadow_audit_sequence ON shadow_execution_audit(sequence_id);
