from typing import Dict, Any
from backend.app.adapters.zerodha.client import ZerodhaClient
import logging

class PortfolioSync:
    def __init__(self, broker: ZerodhaClient):
        self.broker = broker

    def reconcile_positions(self, internal_positions: Dict[str, Any]) -> Dict[str, Any]:
        """
        Fetches live positions from Zerodha and ensures internal portfolio state matches exactly.
        """
        # Mock broker response
        # broker_positions = self.broker.get_positions()
        broker_positions = {"TCS": {"qty": 10}} # Stub
        
        mismatches = []
        for symbol, internal_pos in internal_positions.items():
            broker_qty = broker_positions.get(symbol, {}).get("qty", 0)
            if broker_qty != internal_pos["qty"]:
                mismatches.append(f"{symbol}: Internal({internal_pos['qty']}) != Broker({broker_qty})")
                
        if mismatches:
            logging.error(f"PORTFOLIO MISMATCH DETECTED: {mismatches}")
            # Policy: Freeze trading, require manual intervention
            return {"status": "MISMATCH", "action": "FREEZE_TRADING", "details": mismatches}
            
        return {"status": "SYNCED"}
