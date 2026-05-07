from fastapi import APIRouter, HTTPException
from typing import Dict, Any
from backend.app.core.execution.emergency import KillSwitchManager

router = APIRouter()

@router.post("/intents/{intent_id}/approve")
def approve_intent(intent_id: str) -> Dict[str, Any]:
    """
    Manual or programmatic approval of a TradeIntent.
    Fires the pre-trade validator and sends to live engine.
    """
    # 1. Fetch intent from DB (Mocked)
    intent = {"intent_id": intent_id, "status": "CREATED"}
    
    if intent["status"] != "CREATED":
        raise HTTPException(status_code=400, detail="Intent not in CREATED state")
        
    # 2. Check Global Kill Switch explicitly before any heavy processing
    switches = KillSwitchManager.get_switches()
    if not switches.get("GLOBAL_TRADING_ENABLED", True):
        raise HTTPException(status_code=403, detail="GLOBAL KILL SWITCH ACTIVE")
        
    # 3. In real flow, send to PreTradeValidator then LiveExecutionEngine
    return {"status": "SUCCESS", "message": "Intent routed to execution engine"}

@router.post("/system/kill-switch")
def trigger_kill_switch(reason: str = "MANUAL_OVERRIDE") -> Dict[str, Any]:
    KillSwitchManager.trigger_global_kill(reason)
    return {"status": "SUCCESS", "message": f"Global Kill Switch activated: {reason}"}
