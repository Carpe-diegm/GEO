from typing import Dict

# Stub for Redis interaction
_global_flags = {
    "GLOBAL_TRADING_ENABLED": True
}

class KillSwitchManager:
    @staticmethod
    def get_switches() -> Dict[str, bool]:
        """
        Fetches all granular kill switch flags from Redis.
        """
        return _global_flags

    @staticmethod
    def trigger_global_kill(reason: str):
        """
        Instantly halts all new executions globally.
        """
        _global_flags["GLOBAL_TRADING_ENABLED"] = False
        print(f"🚨 GLOBAL KILL SWITCH TRIGGERED: {reason} 🚨")

    @staticmethod
    def trigger_symbol_kill(symbol: str, reason: str):
        """
        Halts trading on a specific symbol (e.g. erratic data feed).
        """
        _global_flags[f"SYMBOL_OFF_{symbol}"] = False
        print(f"🚨 SYMBOL KILL SWITCH TRIGGERED [{symbol}]: {reason} 🚨")
