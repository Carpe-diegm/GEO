import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Numeric, String, ForeignKey, Integer, Boolean
from sqlalchemy.dialects.postgresql import UUID, JSONB
from backend.app.db.base import Base

class LiveExecutionValidation(Base):
    """
    Source of truth for live rollout analysis.
    Tracks the 'Shadow Paper' fill vs the 'Actual Live' fill for every live intent.
    """
    __tablename__ = "live_execution_validation"

    id                   = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    intent_id            = Column(UUID(as_uuid=True), nullable=False, index=True)
    symbol               = Column(String(32),        nullable=False)

    paper_fill_price     = Column(Numeric(18, 6),    nullable=False)
    live_fill_price      = Column(Numeric(18, 6),    nullable=False)
    live_reality_gap     = Column(Numeric(10, 6),    nullable=False)

    paper_slippage_bps   = Column(Numeric(10, 4),    nullable=False)
    live_slippage_bps    = Column(Numeric(10, 4),    nullable=False)

    broker_latency_ms    = Column(Numeric(10, 2),    nullable=False)
    
    # ── Phase 6.2 Adaptive Sizing ──
    executed_notional    = Column(Numeric(18, 2),    nullable=True)
    adaptive_multiplier  = Column(Numeric(10, 4),    nullable=True)
    adaptive_signal_strength = Column(String(16),    nullable=True) # LOW/MEDIUM/HIGH
    candidate_regime     = Column(String(16),        nullable=True) # GREEN/YELLOW/RED
    active_regime        = Column(String(16),        nullable=True) # GREEN/YELLOW/RED
    counterfactual_delta = Column(Numeric(10, 4),    nullable=True) # For 6.2A usefulness scoring
    
    # ── Phase 7 Capital Contention ──
    capital_queue_wait_ms = Column(Numeric(10, 2),   nullable=True)
    concurrent_intent_count = Column(Integer,        nullable=True)
    concurrency_overlap_id = Column(UUID(as_uuid=True), nullable=True)

    # ── Phase 8 Decision Scoring ──
    decision_score          = Column(Numeric(5, 2),  nullable=True)
    decision_action         = Column(String(32),     nullable=True) # LIVE, WATCH, SKIP
    regime_state            = Column(String(32),     nullable=True) # TRENDING, SIDEWAYS, VOLATILE, LOW_VOL
    decision_reason_codes   = Column(JSONB,          nullable=True)
    decision_component_scores = Column(JSONB,        nullable=True)
    counterfactual_decision_alpha_bps = Column(Numeric(10, 4), nullable=True)

    # ── Phase 8C Portfolio Capacity Prioritization ──
    priority_score          = Column(Numeric(5, 2),  nullable=True)
    priority_rank           = Column(Integer,        nullable=True)
    deferred_by_capacity    = Column(String(32),     nullable=True) # Usually boolean, using string for safety/sqlite compat or just boolean
    deferred_reason         = Column(String(64),     nullable=True)
    counterfactual_priority_alpha_bps = Column(Numeric(10, 4), nullable=True)
    priority_selected_counterfactual = Column(String(32), nullable=True) # boolean proxy

    # ── Phase 9A Adaptive Sector Capacity Calibration ──
    sector_capacity_state            = Column(String(32),     nullable=True) # EXPAND, HOLD, CONTRACT
    sector_capacity_score            = Column(Numeric(10, 4), nullable=True)
    sector_capacity_shadow_cap       = Column(Numeric(10, 2), nullable=True)
    sector_congestion_cost_bps       = Column(Numeric(10, 4), nullable=True)
    sector_deferred_opportunity_bps  = Column(Numeric(10, 4), nullable=True)
    sector_capacity_reason_codes     = Column(JSONB,          nullable=True)

    # ── Phase 9C Governance Provenance ──
    strategy_version    = Column(String(32),  nullable=True)
    deployment_epoch    = Column(Integer,     nullable=True)
    config_hash         = Column(String(32),  nullable=True)

    # ── Phase 10A Telecom Expansion Observe-Only ──
    telecom_shadow_expand           = Column(String(8),      nullable=True)  # 'True'/'False'
    telecom_shadow_expand_alpha_bps = Column(Numeric(10, 4), nullable=True)
    telecom_shadow_expand_reason    = Column(String(64),     nullable=True)
    telecom_expand_blocked_by_regime = Column(String(8),     nullable=True) # boolean proxy

    # ── Phase 13A IT Expansion Observe-Only ──
    it_shadow_expand       = Column(Boolean,        nullable=True)
    it_shadow_alpha_bps    = Column(Numeric,        nullable=True)

    # ── Phase 11A/12A Regime Observer ──
    regime_state        = Column(String(16),        nullable=True) # NORMAL, VOLATILE, STRESSED
    regime_state_smoothed = Column(String(16),      nullable=True) # Smoothed label
    regime_vol_bucket   = Column(Numeric(10, 4),    nullable=True) # Raw max(spread, wait)

    # ── Phase 14A Portfolio Interaction Telemetry ──
    adaptive_snapshot           = Column(String,      nullable=True)
    adaptive_concurrency        = Column(Integer,     nullable=True)
    adaptive_interference_flag  = Column(Boolean,     nullable=True)
    expansion_slot_owner        = Column(String(16),  nullable=True) # TELECOM / IT / NULL

    # ── Phase 14C Expansion Selection Quality ──
    telecom_potential_alpha     = Column(Numeric(10, 4), nullable=True)
    it_potential_alpha          = Column(Numeric(10, 4), nullable=True)
    selection_efficiency_flag   = Column(Boolean,        nullable=True)

    # ── Phase 15A Alpha-Based Selection (Observer) ──
    hypothetical_alpha_winner   = Column(String(16),     nullable=True) # TELECOM / IT / NULL
    potential_alpha_diff        = Column(Numeric(10, 4), nullable=True)

    # ── Phase 16B: Allocation Confidence Telemetry ──
    winner_alpha                = Column(Numeric(10, 4), nullable=True)
    runner_up_alpha             = Column(Numeric(10, 4), nullable=True)
    alpha_gap                   = Column(Numeric(10, 4), nullable=True)
    confidence_bucket           = Column(String(16),     nullable=True) # LOW, MEDIUM, HIGH

    # ── Phase 16D: Suppression Tradeoff Audit (Observe-Only) ──
    suppression_contention_event          = Column(Boolean,        nullable=True)
    suppression_applied                   = Column(Boolean,        nullable=True)
    suppression_threshold_bps             = Column(Numeric(10, 4), nullable=True)
    suppression_alpha_forgone_bps         = Column(Numeric(10, 4), nullable=True)
    suppression_slippage_budget_saved_bps = Column(Numeric(10, 4), nullable=True)
    suppression_net_tradeoff_bps          = Column(Numeric(10, 4), nullable=True)
    captured_alpha_bps                    = Column(Numeric(10, 4), nullable=True)

    # ── Phase 17B: Fill-Health Context (Observe-Only) ──
    recent_fill_slippage = Column(Numeric(10, 4), nullable=True)
    fill_health_state    = Column(String(16),     nullable=True) # HEALTHY, SOFT, DEGRADED

    # ── Phase 19A: Expansion Recency Telemetry (Observe-Only) ──
    expansion_recency_window            = Column(Integer,         nullable=True)
    expansion_recency_telecom_wins      = Column(Integer,         nullable=True)
    expansion_recency_it_wins           = Column(Integer,         nullable=True)
    expansion_recency_telecom_share_pct = Column(Numeric(10, 4), nullable=True)
    expansion_recency_it_share_pct      = Column(Numeric(10, 4), nullable=True)

    # NONE / SYMBOL_FREEZE / GLOBAL_PAPER_FALLBACK
    rollback_action      = Column(String(32),        nullable=False)

    created_at           = Column(DateTime(timezone=True), nullable=False,
                                  default=lambda: datetime.now(timezone.utc))
