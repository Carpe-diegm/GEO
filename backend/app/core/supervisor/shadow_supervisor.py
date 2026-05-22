from typing import Any, Optional
from datetime import datetime, timezone
import logging
import asyncio

from backend.app.core.supervisor.base import BaseSupervisor, SupervisorStatus
from backend.app.core.supervisor.guardrails import Guardrails
from backend.app.core.supervisor.shadow_logger import ShadowLogger
from backend.app.core.supervisor.approval_queue import ApprovalQueue, PendingDecision
from backend.app.core.supervisor.utils import generate_proposal_id
from backend.app.core.execution.router import SystemMode
import time

logger = logging.getLogger(__name__)

class LiveShadowSupervisor(BaseSupervisor):
    """
    Supervisor for Live Shadow Testing & Human Approval.
    Enforces SHADOW mode and monitors operational stability.
    """
    def __init__(self, router: Any, guardrails: Guardrails, shadow_logger: ShadowLogger, approval_queue: Optional[ApprovalQueue] = None):
        super().__init__(name="LiveShadow")
        self.router = router
        self.guardrails = guardrails
        self.shadow_logger = shadow_logger
        self.approval_queue = approval_queue
        self.timing_deltas = [] # List of (market_ts, decision_ts, delta)

    async def process_intent(self, intent: Any, market_snapshot: dict) -> dict:
        # 1. Operational Safeguards (Pre-Router)
        if not self.check_rate_limit():
            self.file_logger.warning(f"BLOCKED: RATE_LIMIT_EXCEEDED | Intent={intent.symbol}")
            res = {"status": "BLOCKED", "reason": "RATE_LIMIT_EXCEEDED", "market_symbol": intent.symbol}
            self._persist_block(intent, res, market_snapshot)
            return res

        if self.guardrails.check_kill_switch():
            self.status = SupervisorStatus.HALTED
            self.file_logger.error(f"BLOCKED: KILL_SWITCH_TRIGGERED | Intent={intent.symbol}")
            res = {"status": "BLOCKED", "reason": "KILL_SWITCH_TRIGGERED", "market_symbol": intent.symbol}
            self._persist_block(intent, res, market_snapshot)
            return res

        if not self.guardrails.check_heartbeat(self.last_heartbeat):
            self.status = SupervisorStatus.DEGRADED
            self.file_logger.warning(f"BLOCKED: STALE_FEED | Intent={intent.symbol}")
            res = {"status": "BLOCKED", "reason": "STALE_FEED", "market_symbol": intent.symbol}
            self._persist_block(intent, res, market_snapshot)
            return res

        # 2. Timing Analysis
        market_ts = market_snapshot.get("timestamp") or datetime.now(timezone.utc).timestamp()
        decision_start_ts = datetime.now(timezone.utc).timestamp()
        
        # 3. Call Allocator Core (Forced SHADOW)
        # The core remains unaware of the supervisor's live context
        try:
            result = await self.router.execute(
                intent=intent,
                market_snapshot=market_snapshot,
                system_mode=SystemMode.SHADOW,
                kill_switches={}, # Managed by supervisor now
                recent_executions=market_snapshot.get("recent_executions", [])
            )
        except Exception as e:
            logger.error(f"SUPERVISOR: Router execution failed: {str(e)}")
            return {"status": "ERROR", "reason": "INTERNAL_CORE_FAILURE"}

        # 4. Decision Attribution & Monitoring
        decision_end_ts = datetime.now(timezone.utc).timestamp()
        latency = decision_end_ts - decision_start_ts
        drift = decision_start_ts - market_ts
        self.timing_deltas.append((market_ts, decision_start_ts, drift))
        
        # 5. Stability Monitoring
        current_regime = result.get("regime_state", "UNKNOWN")
        if not self.guardrails.track_regime_stability(current_regime):
            logger.warning("SUPERVISOR: Entering DEGRADED state due to regime instability")
            self.status = SupervisorStatus.DEGRADED

        # 6. Institutional Persistence (Dual Logging)
        # Enrich result with operational metadata for audit trail
        result.update({
            "intent_id": getattr(intent, 'intent_id', 'N/A'),
            "market_symbol": getattr(intent, 'symbol', 'N/A'),
            "timestamp": market_ts,
            "timing_drift": drift,
            "supervisor_state": self.status
        })
        
        # We also need to inject recency share if available in the router
        # For now, we mock it if missing to maintain schema integrity
        if "telecom_share_pct" not in result:
            result["telecom_share_pct"] = 0.5 # Default mock
            result["it_share_pct"] = 0.5
            
        # Phase 22: Inject metadata from market snapshot if provided
        if "policy_metadata" in market_snapshot:
            result["policy_metadata"] = market_snapshot["policy_metadata"]
            if "allocator" in market_snapshot["policy_metadata"]:
                result["policy_version"] = market_snapshot["policy_metadata"]["allocator"].get("version", result.get("policy_version"))
            
        # Phase 20E/21/23: Human Approval Interception & Governance Formalization
        if self.approval_queue and result.get("status") in ("FILLED", "PROPOSED"):
            # Generate deterministic time-sortable ID
            prop_id = generate_proposal_id()
            result["proposal_id"] = prop_id
            result["proposal_created_at"] = time.time()
            
            # Queue it, do not persist yet
            pending = PendingDecision(intent=intent, result=result, market_snapshot=market_snapshot)
            queued = await self.approval_queue.enqueue(pending)
            if queued:
                result["status"] = "PENDING_APPROVAL"
                logger.info(f"SUPERVISOR [Queue]: Enqueued {intent.symbol} for human approval (ID: {prop_id}).")
                return result
            else:
                # Queue full, auto-reject or bypass?
                # We auto-suppress if the queue is full to avoid backlog
                result["status"] = "SUPPRESSED"
                result["reason"] = "QUEUE_FULL"
                result["decision_source"] = "system"
                result["proposal_resolved_at"] = time.time()
                logger.warning(f"SUPERVISOR [Queue]: Queue full. Suppressed {intent.symbol}.")
                # Fall through to persist
            
        # Automatic resolution (e.g. BLOCKED, SUPPRESSED)
        if result.get("status") not in ("PENDING_APPROVAL", "FILLED"):
            if "decision_source" not in result:
                result["decision_source"] = "system"
                result["proposal_resolved_at"] = time.time()
                
        self.shadow_logger.persist(result)
        return result

    def _persist_block(self, intent: Any, result: dict, market_snapshot: dict):
        """Helper to log blocked decisions without router involvement."""
        market_ts = market_snapshot.get("timestamp") or datetime.now(timezone.utc).timestamp()
        result.update({
            "intent_id": getattr(intent, 'intent_id', 'N/A'),
            "market_symbol": getattr(intent, 'symbol', 'N/A'),
            "timestamp": market_ts,
            "timing_drift": datetime.now(timezone.utc).timestamp() - market_ts,
            "supervisor_state": self.status,
            "regime_state": "UNKNOWN",
            "winner": "NONE",
            "winner_alpha": 0.0,
            "runner_up_alpha": 0.0,
            "alpha_gap": 0.0,
            "confidence_bucket": "NONE",
            "telecom_share_pct": 0.0,
            "it_share_pct": 0.0
        })
        self.shadow_logger.persist(result)
