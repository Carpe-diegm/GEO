-- Phase 5.6 Migration: Paper Trading Tables
-- Apply with: psql $DATABASE_URL -f this_file.sql

-- ─────────────────────────────────────────────
-- 1. paper_trades
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS paper_trades (
    paper_trade_id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    intent_id               UUID        NOT NULL,
    decision_id             UUID        NOT NULL,
    client_order_id         VARCHAR(64),

    symbol                  VARCHAR(32) NOT NULL,
    side                    VARCHAR(8)  NOT NULL,
    session_date            DATE        NOT NULL,

    requested_qty           INTEGER     NOT NULL,
    filled_qty              INTEGER     NOT NULL,
    remaining_qty           INTEGER     NOT NULL,

    decision_price          NUMERIC(18,6) NOT NULL,
    simulated_fill_price    NUMERIC(18,6) NOT NULL,
    simulated_slippage_bps  NUMERIC(10,4) NOT NULL,
    latency_ms              INTEGER       NOT NULL,

    status                  VARCHAR(32) NOT NULL,
    -- IST phase tag stamped at write time; UTC value stored in created_at.
    -- Avoids timezone reconstruction during post-session analysis.
    market_phase            VARCHAR(16) NOT NULL DEFAULT 'NORMAL',  -- OPEN/NORMAL/MIDDAY/CLOSE/AFTER
    execution_policy        VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',  -- ACTIVE/OBSERVE_ONLY

    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    filled_at               TIMESTAMPTZ,

    CONSTRAINT uq_paper_trades_intent_id      UNIQUE (intent_id),
    CONSTRAINT uq_paper_trades_client_order   UNIQUE (client_order_id)
);

CREATE INDEX IF NOT EXISTS idx_paper_trades_symbol_time
    ON paper_trades (symbol, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_paper_trades_decision
    ON paper_trades (decision_id);

CREATE INDEX IF NOT EXISTS idx_paper_trades_session_date
    ON paper_trades (session_date);

-- composite: session-level time-range queries used by promotion gate
CREATE INDEX IF NOT EXISTS idx_paper_trades_session_time
    ON paper_trades (session_date, created_at DESC);

-- phase-bucket analysis: clustering drift/slippage by OPEN/MIDDAY/CLOSE
CREATE INDEX IF NOT EXISTS idx_paper_trades_phase_time
    ON paper_trades (market_phase, created_at DESC);

-- ─────────────────────────────────────────────
-- 2. validation_logs  (raw event-level only)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS validation_logs (
    validation_id           UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    paper_trade_id          UUID,
    decision_id             UUID,

    symbol                  VARCHAR(32)   NOT NULL,

    expected_price          NUMERIC(18,6) NOT NULL,
    simulated_fill_price    NUMERIC(18,6) NOT NULL,

    drift_pct               NUMERIC(10,6) NOT NULL,
    slippage_error_bps      NUMERIC(10,4) NOT NULL,

    drift_tier              VARCHAR(32)   NOT NULL,
    validator_action        VARCHAR(64)   NOT NULL,
    market_phase            VARCHAR(16)   NOT NULL DEFAULT 'NORMAL',  -- OPEN/NORMAL/MIDDAY/CLOSE/AFTER
    execution_policy        VARCHAR(16)   NOT NULL DEFAULT 'ACTIVE',  -- ACTIVE/OBSERVE_ONLY

    created_at              TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_validation_logs_symbol_time
    ON validation_logs (symbol, created_at DESC);

-- rolling-window queries always order by time — this index covers them
CREATE INDEX IF NOT EXISTS idx_validation_logs_time
    ON validation_logs (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_validation_logs_paper_trade
    ON validation_logs (paper_trade_id);

-- phase-bucket clustering: drift spikes by OPEN/MIDDAY/CLOSE
CREATE INDEX IF NOT EXISTS idx_validation_logs_phase_time
    ON validation_logs (market_phase, created_at DESC);

-- ─────────────────────────────────────────────
-- 3. execution_anomalies
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS execution_anomalies (
    anomaly_id      UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    paper_trade_id  UUID,

    symbol          VARCHAR(32),
    anomaly_type    VARCHAR(64) NOT NULL,
    severity        VARCHAR(16) NOT NULL,

    blocking        BOOLEAN     NOT NULL DEFAULT TRUE,
    resolved        BOOLEAN     NOT NULL DEFAULT FALSE,
    market_phase    VARCHAR(16) NOT NULL DEFAULT 'NORMAL',  -- OPEN/NORMAL/MIDDAY/CLOSE/AFTER

    metadata_json   JSONB,

    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_execution_anomalies_open
    ON execution_anomalies (resolved, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_execution_anomalies_blocking
    ON execution_anomalies (blocking, resolved);

-- partial index: unresolved blocking anomalies are the only ones the promotion
-- gate checks — this makes that lookup O(1) rather than a full table scan
CREATE INDEX IF NOT EXISTS idx_execution_anomalies_blocking_open
    ON execution_anomalies (blocking, created_at DESC)
    WHERE resolved = FALSE;

-- phase-bucket: quickly find which session phase produces the most anomalies
CREATE INDEX IF NOT EXISTS idx_execution_anomalies_phase_time
    ON execution_anomalies (market_phase, created_at DESC);

-- ─────────────────────────────────────────────
-- 4. live_execution_validation (Shadow Paper)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS live_execution_validation (
    id                   UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    intent_id            UUID          NOT NULL,
    symbol               VARCHAR(32)   NOT NULL,

    paper_fill_price     NUMERIC(18,6) NOT NULL,
    live_fill_price      NUMERIC(18,6) NOT NULL,
    live_reality_gap     NUMERIC(10,6) NOT NULL,

    paper_slippage_bps   NUMERIC(10,4) NOT NULL,
    live_slippage_bps    NUMERIC(10,4) NOT NULL,

    broker_latency_ms    NUMERIC(10,2) NOT NULL,
    
    -- Phase 6.2 Adaptive Sizing
    executed_notional    NUMERIC(18,2),
    adaptive_multiplier  NUMERIC(10,4),
    adaptive_signal_strength VARCHAR(16),
    candidate_regime     VARCHAR(16),
    active_regime        VARCHAR(16),
    counterfactual_delta NUMERIC(10,4),

    -- Phase 7 Capital Contention
    capital_queue_wait_ms    NUMERIC(10,2),
    concurrent_intent_count  INTEGER,
    concurrency_overlap_id   UUID,

    -- Phase 8 Decision Scoring
    decision_score          NUMERIC(5,2),
    decision_action         VARCHAR(32), -- LIVE, WATCH, SKIP
    regime_state            VARCHAR(32), -- TRENDING, SIDEWAYS, VOLATILE, LOW_VOL
    decision_reason_codes   JSONB,
    decision_component_scores JSONB,
    counterfactual_decision_alpha_bps NUMERIC(10,4),

    -- Phase 8C Portfolio Capacity Prioritization
    priority_score          NUMERIC(5,2),
    priority_rank           INTEGER,
    deferred_by_capacity    BOOLEAN,
    deferred_reason         VARCHAR(64),
    counterfactual_priority_alpha_bps NUMERIC(10,4),
    priority_selected_counterfactual BOOLEAN,

    -- Phase 9A Adaptive Sector Capacity Calibration
    sector_capacity_state            VARCHAR(32), -- EXPAND, HOLD, CONTRACT
    sector_capacity_score            NUMERIC(10,4),
    sector_capacity_shadow_cap       NUMERIC(10,2),
    sector_congestion_cost_bps       NUMERIC(10,4),
    sector_deferred_opportunity_bps  NUMERIC(10,4),
    sector_capacity_reason_codes     JSONB,

    -- Phase 9C Governance Provenance
    strategy_version    VARCHAR(32),
    deployment_epoch    INTEGER,
    config_hash         VARCHAR(32),

    -- Phase 10A Telecom Expansion Observe-Only
    telecom_shadow_expand            BOOLEAN,
    telecom_shadow_expand_alpha_bps  NUMERIC(10,4),
    telecom_shadow_expand_reason     VARCHAR(64),
    telecom_expand_blocked_by_regime BOOLEAN,

    -- Phase 13A IT Expansion Observe-Only
    it_shadow_expand       BOOLEAN,
    it_shadow_alpha_bps    NUMERIC(10,4),

    -- Phase 11A/12A Regime Observer
    regime_state        VARCHAR(16),
    regime_state_smoothed VARCHAR(16),
    regime_vol_bucket   NUMERIC(10,4),

    rollback_action      VARCHAR(32)   NOT NULL,  -- NONE / SYMBOL_FREEZE / GLOBAL_PAPER_FALLBACK

    created_at           TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_live_exec_intent
    ON live_execution_validation (intent_id);

CREATE INDEX IF NOT EXISTS idx_live_exec_symbol_time
    ON live_execution_validation (symbol, created_at DESC);

-- Phase 13A IT Expansion Observe-Only
ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS it_shadow_expand BOOLEAN;

ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS it_shadow_alpha_bps NUMERIC;

-- Phase 14A Portfolio Interaction Telemetry
ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS adaptive_snapshot VARCHAR;

ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS adaptive_concurrency INTEGER;

ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS adaptive_interference_flag BOOLEAN;

ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS expansion_slot_owner VARCHAR(16);

-- Phase 14C Expansion Selection Quality
ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS telecom_potential_alpha NUMERIC;

ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS it_potential_alpha NUMERIC;

ALTER TABLE live_execution_validation
ADD COLUMN IF NOT EXISTS selection_efficiency_flag BOOLEAN;

-- Phase 15A Alpha-Based Selection (Observer)
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS hypothetical_alpha_winner VARCHAR(16);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS potential_alpha_diff NUMERIC(10, 4);

-- Phase 16B: Allocation Confidence Telemetry
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS winner_alpha NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS runner_up_alpha NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS alpha_gap NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS confidence_bucket VARCHAR(16);

-- Phase 16D: Suppression Tradeoff Audit (Observe-Only)
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS suppression_contention_event BOOLEAN;
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS suppression_applied BOOLEAN;
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS suppression_threshold_bps NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS suppression_alpha_forgone_bps NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS suppression_slippage_budget_saved_bps NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS suppression_net_tradeoff_bps NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS captured_alpha_bps NUMERIC(10, 4);

-- Phase 17B: Fill-Health Context (Observe-Only)
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS recent_fill_slippage NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS fill_health_state VARCHAR(16);

-- Phase 19A: Expansion Recency Telemetry (Observe-Only)
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS expansion_recency_window INTEGER;
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS expansion_recency_telecom_wins INTEGER;
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS expansion_recency_it_wins INTEGER;
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS expansion_recency_telecom_share_pct NUMERIC(10, 4);
ALTER TABLE live_execution_validation ADD COLUMN IF NOT EXISTS expansion_recency_it_share_pct NUMERIC(10, 4);
