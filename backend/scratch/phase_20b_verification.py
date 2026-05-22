import asyncio
import uuid
import os
import logging
from datetime import datetime, timezone
from unittest.mock import MagicMock

from backend.app.core.supervisor.shadow_supervisor import LiveShadowSupervisor
from backend.app.core.supervisor.guardrails import Guardrails
from backend.app.core.supervisor.shadow_logger import ShadowLogger

async def verify_dual_persistence():
    print("\n### Phase 20B Dual Persistence Verification")
    
    # 1. Setup with NO DB (Testing Fallback)
    guardrails = Guardrails()
    shadow_logger = ShadowLogger(db_session=None)
    
    router = MagicMock()
    async def mock_execute(*args, **kwargs):
        return {
            "status": "FILLED",
            "winner": "TELECOM",
            "winner_alpha": 5.5,
            "regime_state": "NORMAL",
            "confidence_bucket": "HIGH"
        }
    router.execute = mock_execute
    
    supervisor = LiveShadowSupervisor(router, guardrails, shadow_logger)
    
    # 2. Process Intent
    intent = type('MockIntent', (), {'symbol': 'TEST_SYM', 'sector': 'TELECOM', 'intent_id': uuid.uuid4()})
    snapshot = {"timestamp": datetime.now(timezone.utc).timestamp()}
    
    print("Processing intent with NO DB session...")
    await supervisor.process_intent(intent, snapshot)
    
    # 3. Verify File Parity
    if os.path.exists("logs/shadow_audit.log"):
        with open("logs/shadow_audit.log", "r") as f:
            last_line = f.readlines()[-1]
            print(f"File Audit Line: {last_line.strip()}")
            if "TEST_SYM" in last_line:
                print("SUCCESS: File parity log captured decision correctly.")
            else:
                print("FAILURE: Intent details missing from log.")
    else:
        print("FAILURE: logs/shadow_audit.log not found.")

if __name__ == "__main__":
    asyncio.run(verify_dual_persistence())
