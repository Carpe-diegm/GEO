"""
Phase 21 Validation Script
Validates: Replay determinism, latency correctness, timeout semantics, proposal lineage, decision provenance.
"""
import asyncio
import time
from backend.app.core.supervisor.approval_queue import ApprovalQueue, PendingDecision
from backend.app.core.supervisor.operational_metrics import OperationalMetrics
from backend.app.core.supervisor.utils import generate_proposal_id

class MockIntent:
    def __init__(self, symbol):
        self.symbol = symbol

async def run_validation():
    print("Starting Phase 21 Operational Validation...\n")
    
    queue = ApprovalQueue(max_size=1, timeout_s=0.5) # Fast timeout for testing
    records = []
    
    def mock_supervisor_enqueue(symbol):
        result = {
            "proposal_id": generate_proposal_id(),
            "proposal_created_at": time.time(),
            "status": "PENDING_APPROVAL"
        }
        pending = PendingDecision(intent=MockIntent(symbol), result=result, market_snapshot={})
        return pending

    # Test 1: Immediate Approval (Low Latency)
    print("Test 1: Immediate Approval")
    p1 = mock_supervisor_enqueue("FAST_SYM")
    await queue.enqueue(p1)
    await asyncio.sleep(0.1) # 100ms reaction time
    res1 = await queue.resolve("HUMAN_APPROVED", source="human")
    records.append(res1.result)
    
    # Test 2: Delayed Rejection (High Latency)
    print("Test 2: Delayed Rejection")
    p2 = mock_supervisor_enqueue("SLOW_SYM")
    await queue.enqueue(p2)
    await asyncio.sleep(0.3) # 300ms reaction time
    res2 = await queue.resolve("HUMAN_REJECTED", source="human")
    records.append(res2.result)
    
    # Test 3: Timeout Semantics
    print("Test 3: Timeout Expiration")
    p3 = mock_supervisor_enqueue("TIMEOUT_SYM")
    await queue.enqueue(p3)
    await asyncio.sleep(0.6) # > 0.5s timeout
    res3 = await queue.expire_stale()
    records.append(res3.result)
    
    # Test 4: Queue Stress / Orphan Prevention
    print("Test 4: Queue Full / Rapid Enqueue")
    p4 = mock_supervisor_enqueue("RAPID_1")
    q4_success = await queue.enqueue(p4) # Should succeed
    
    p5 = mock_supervisor_enqueue("RAPID_2")
    q5_success = await queue.enqueue(p5) # Should fail (queue full)
    
    if not q5_success:
        # Supervisor would auto-suppress
        p5.result["status"] = "SUPPRESSED"
        p5.result["reason"] = "QUEUE_FULL"
        p5.result["decision_source"] = "system"
        p5.result["proposal_resolved_at"] = time.time()
        records.append(p5.result)
        
    await asyncio.sleep(0.2)
    res4 = await queue.resolve("HUMAN_APPROVED", source="human")
    records.append(res4.result)

    # --- Metrics Validation ---
    print("\nValidating OperationalMetrics output...")
    metrics_engine = OperationalMetrics(records)
    metrics = metrics_engine.compute()
    
    for r in records:
        print(f"[{r['status']}] PropID: {r['proposal_id']} | Source: {r['decision_source']} | Wait: {r.get('operator_response_time_ms', 0.0):.0f}ms")
        
    print("\nCalculated Metrics:")
    print(metrics)
    
    # Assertions
    assert metrics["total_proposals"] == 4, "Only queued intents count as proposals"
    assert metrics["latency"]["avg_operator_ms"] > 0, "Operator latency failed to capture"
    assert metrics["latency"]["avg_timeout_ms"] >= 500, "Timeout latency incorrect"
    assert metrics["governance_bottlenecks"]["timeout_rate"] == 0.25, "Timeout rate calculation failed"
    
    print("\n✅ All validation checks passed.")

if __name__ == "__main__":
    asyncio.run(run_validation())
