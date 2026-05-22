"""
Phase 21.2 — GEO Operational Analytics Engine
Computes telemetry regarding human governance, queue bottlenecks, and system stability.
STRICTLY PURE: This module only analyzes records, it does not mutate state.
"""
from typing import List, Dict, Any

class OperationalMetrics:
    def __init__(self, records: List[Dict[str, Any]]):
        self.records = records

    def compute(self) -> Dict[str, Any]:
        """Calculates operational intelligence metrics from raw audit records."""
        total_proposals = 0
        human_approved = 0
        human_rejected = 0
        timed_out = 0
        
        queue_waits = []
        operator_latencies = []
        ingest_latencies = []

        for r in self.records:
            status = r.get("status")
            source = r.get("decision_source")
            created_at = r.get("proposal_created_at")
            resolved_at = r.get("proposal_resolved_at")
            ingest_ms = r.get("ingest_latency_ms")
            
            # Feed Health
            if ingest_ms is not None:
                ingest_latencies.append(ingest_ms)
            
            # Only analyze actual queued proposals
            if status in ("HUMAN_APPROVED", "HUMAN_REJECTED", "APPROVAL_TIMEOUT"):
                total_proposals += 1
                
                if status == "HUMAN_APPROVED":
                    human_approved += 1
                elif status == "HUMAN_REJECTED":
                    human_rejected += 1
                elif status == "APPROVAL_TIMEOUT":
                    timed_out += 1
                
                # Latency Analysis
                if created_at and resolved_at:
                    total_resolution_ms = (resolved_at - created_at) * 1000.0
                    
                    # If human intervened, the total resolution is the operator latency
                    if source == "human":
                        operator_latencies.append(total_resolution_ms)
                    elif source == "timeout":
                        queue_waits.append(total_resolution_ms)
                else:
                    # Fallback to the legacy/Phase 20E single field if no timestamps exist
                    op_time = r.get("operator_response_time_ms")
                    if op_time is not None:
                        if source == "human":
                            operator_latencies.append(op_time)
                        elif source == "timeout":
                            queue_waits.append(op_time)

        def safe_avg(lst: List[float]) -> float:
            return sum(lst) / len(lst) if lst else 0.0
            
        def safe_max(lst: List[float]) -> float:
            return max(lst) if lst else 0.0

        return {
            "total_proposals": total_proposals,
            "governance_bottlenecks": {
                "human_rejection_rate": (human_rejected / total_proposals) if total_proposals else 0.0,
                "timeout_rate": (timed_out / total_proposals) if total_proposals else 0.0,
                "approval_rate": (human_approved / total_proposals) if total_proposals else 0.0,
            },
            "latency": {
                "avg_operator_ms": safe_avg(operator_latencies),
                "max_operator_ms": safe_max(operator_latencies),
                "avg_timeout_ms": safe_avg(queue_waits),
            },
            "system": {
                "avg_ingest_ms": safe_avg(ingest_latencies),
                "max_ingest_ms": safe_max(ingest_latencies),
            }
        }
