from typing import Dict, Any

class FailureSimulator:
    @staticmethod
    def inject_failures(data_state: Dict[str, Any], scenario: str = "NONE") -> Dict[str, Any]:
        """
        Intentionally corrupts data state to test circuit breaker logic
        """
        if scenario == "HIGH_LATENCY":
            data_state["drift_status"] = "CRITICAL"
        elif scenario == "STALE_DATA":
            data_state["api_failure"] = True
        elif scenario == "MISSING_INDICATORS":
            data_state["indicators_missing"] = True
            
        return data_state
