"""
Phase 22.2 — GEO Policy Comparator Core Engine
Groups and compares historical sessions by Policy.
Separates metrics into: Policy Behavior, Governance Impact, Operational Stability.
Strictly offline/read-only (pure functions).
"""
from typing import List, Dict, Any
from collections import defaultdict

class PolicyComparator:
    def __init__(self, records: List[Dict[str, Any]]):
        self.records = records

    def compare(self) -> Dict[str, Any]:
        """
        Groups records by policy_version and computes comparative metrics.
        """
        # Group by policy_version
        grouped = defaultdict(list)
        for r in self.records:
            policy = r.get("policy_version", "unknown")
            grouped[policy].append(r)

        results = {}
        for policy, pol_records in grouped.items():
            results[policy] = self._compute_policy_metrics(pol_records)
            
        return results

    def _compute_policy_metrics(self, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        # Track time bounds for rates (proposals per hour)
        timestamps = [r.get("timestamp").timestamp() for r in records if r.get("timestamp")]
        if timestamps:
            duration_hours = (max(timestamps) - min(timestamps)) / 3600.0
            if duration_hours == 0:
                duration_hours = 0.01 # Avoid div/0 for tiny sessions
        else:
            duration_hours = 1.0

        # Raw counts
        total_intents = len(records)
        total_proposals = 0
        suppressed = 0
        human_approved = 0
        human_rejected = 0
        timed_out = 0
        
        queue_waits = []
        timing_drifts = []
        
        # Phase 22 Deduplication: ReplayStore returns all lifecycle events (e.g. PENDING then FILLED).
        # We only want to analyze the final state per intent/proposal.
        latest_records = {}
        for r in records:
            # Use intent_id as fallback if proposal_id missing
            key = r.get("proposal_id") or r.get("intent_id") or id(r)
            latest_records[key] = r

        for r in latest_records.values():
            status = r.get("status")
            source = r.get("decision_source")
            drift = r.get("timing_drift")
            
            if drift is not None:
                timing_drifts.append(drift)
                
            if status == "SUPPRESSED":
                suppressed += 1
            
            if status in ("HUMAN_APPROVED", "HUMAN_REJECTED", "APPROVAL_TIMEOUT", "PENDING_APPROVAL"):
                total_proposals += 1
                
                # Fetch latency correctly from Phase 21 fields
                created_at = r.get("proposal_created_at")
                resolved_at = r.get("proposal_resolved_at")
                if created_at and resolved_at:
                    queue_waits.append((resolved_at - created_at) * 1000.0)
                else:
                    # Fallback to Phase 20E single field
                    op_time = r.get("operator_response_time_ms")
                    if op_time is not None:
                        queue_waits.append(op_time)

                if status == "HUMAN_APPROVED":
                    human_approved += 1
                elif status == "HUMAN_REJECTED":
                    human_rejected += 1
                elif status == "APPROVAL_TIMEOUT":
                    timed_out += 1

        # Safe aggregations
        def safe_avg(lst): return sum(lst) / len(lst) if lst else 0.0
        def safe_max(lst): return max(lst) if lst else 0.0
        
        # P90 calculation helper
        def p90(lst):
            if not lst: return 0.0
            sorted_lst = sorted(lst)
            idx = int(len(sorted_lst) * 0.9)
            return sorted_lst[min(idx, len(sorted_lst)-1)]

        total_human_decisions = human_approved + human_rejected

        # Grab a snapshot of metadata from the last record to represent this policy's config
        meta = records[-1].get("policy_metadata", {}) if records else {}

        return {
            "metadata": meta,
            "policy_behavior": {
                "total_intents": total_intents,
                "proposal_frequency_per_hr": total_proposals / duration_hours,
                "suppression_rate": (suppressed / total_intents) if total_intents else 0.0,
            },
            "governance_impact": {
                "operator_load_per_hr": total_proposals / duration_hours,
                "governance_acceptance_rate": (human_approved / total_human_decisions) if total_human_decisions else 0.0,
                "human_rejection_rate": (human_rejected / total_human_decisions) if total_human_decisions else 0.0,
                "timeout_rate": (timed_out / total_proposals) if total_proposals else 0.0,
            },
            "operational_stability": {
                "avg_queue_wait_ms": safe_avg(queue_waits),
                "p90_queue_wait_ms": p90(queue_waits),
                "avg_timing_drift_s": safe_avg(timing_drifts),
                "max_timing_drift_s": safe_max(timing_drifts),
            }
        }
