-- Phase 23 Migration: Weighted Allocation Fields
ALTER TABLE shadow_execution_audit ADD COLUMN portfolio_snapshot_id TEXT;
ALTER TABLE shadow_execution_audit ADD COLUMN proposed_weight_pct REAL;
ALTER TABLE shadow_execution_audit ADD COLUMN approved_weight_pct REAL;
ALTER TABLE shadow_execution_audit ADD COLUMN capital_allocated REAL;
ALTER TABLE shadow_execution_audit ADD COLUMN allocation_reasoning_json TEXT;
ALTER TABLE shadow_execution_audit ADD COLUMN scaled_by_invariant INTEGER;
ALTER TABLE shadow_execution_audit ADD COLUMN liquidity_constraint_applied INTEGER;
