from datetime import datetime, timezone
from typing import Dict, Any, List
from backend.app.models.execution import TradeIntent

class PreTradeValidator:
    def __init__(self, config: Dict[str, Any]):
        self.config = config

    def _is_market_open(self, current_time: datetime) -> bool:
        # Strict Market Hours Validation (Assume NSE: 09:15 to 15:30 IST -> 03:45 to 10:00 UTC)
        # Stub logic for demonstration
        hour = current_time.hour
        minute = current_time.minute
        time_val = hour + (minute / 60.0)
        return 3.75 <= time_val <= 10.0

    def validate_intent(self, intent: TradeIntent, market_snapshot: Dict[str, Any], global_kill_switches: Dict[str, bool], recent_executions: List[datetime]) -> Dict[str, Any]:
        """
        Runs exhaustive market reality and safety checks before an APPROVED intent is passed to the Broker Adapter.
        """
        current_time = datetime.now(timezone.utc)
        reasons = []
        
        # 1. Kill Switch Check
        if not global_kill_switches.get("GLOBAL_TRADING_ENABLED", True):
            reasons.append("KILL_SWITCH_GLOBAL_OFF")
            
        if not global_kill_switches.get(f"SYMBOL_OFF_{intent.symbol}", True):
            reasons.append("KILL_SWITCH_SYMBOL_OFF")

        # 2. Expiry Check
        if intent.is_expired(current_time):
            reasons.append("INTENT_EXPIRED")

        # 3. Market Hours
        if not self._is_market_open(current_time):
            reasons.append("MARKET_CLOSED")

        # 4. Liquidity & Spread Check
        avg_volume = market_snapshot.get("avg_volume_5min", 0)
        spread = market_snapshot.get("ask", 0) - market_snapshot.get("bid", 0)
        
        if avg_volume < self.config.get("min_liquidity_threshold", 10000):
            reasons.append("LIQUIDITY_TOO_LOW")
            
        if spread > self.config.get("max_spread_allowed", 2.0):
            reasons.append("SPREAD_TOO_WIDE")

        # 5. Order Throttling (Size limit)
        max_qty = int(avg_volume * self.config.get("max_order_size_pct", 0.02))
        if intent.qty > max_qty:
            reasons.append("ORDER_SIZE_EXCEEDS_VOLUME_CAP")

        # 6. Price Deviation Guard
        current_price = market_snapshot.get("ltp", 0.0)
        deviation_pct = abs(current_price - intent.decision_price) / intent.decision_price if intent.decision_price > 0 else 1.0
        if deviation_pct > self.config.get("max_price_deviation_pct", 0.005): # 0.5% max
            reasons.append(f"PRICE_DEVIATION_HIGH: {deviation_pct*100:.2f}%")

        # 7. Live Slippage Guard
        expected_slippage = spread + (intent.qty / max(avg_volume, 1)) * self.config.get("impact_factor", 0.001)
        if expected_slippage > self.config.get("max_expected_slippage", 1.5):
            reasons.append("EXPECTED_SLIPPAGE_TOO_HIGH")

        # 8. Execution Cooldown (Live)
        if recent_executions:
            last_exec = max(recent_executions)
            if (current_time - last_exec).total_seconds() < self.config.get("execution_cooldown_seconds", 60):
                reasons.append("EXECUTION_COOLDOWN_ACTIVE")

        # 9. Capital Lock (Hard Lock at APPROVED)
        # Assuming internal portfolio fetch happens here
        required_capital = intent.decision_price * intent.qty
        available_capital = self.config.get("available_capital", 100000) # Stub
        if required_capital > available_capital:
            reasons.append("INSUFFICIENT_CAPITAL_LOCK")

        return {
            "valid": len(reasons) == 0,
            "reason_codes": reasons
        }
