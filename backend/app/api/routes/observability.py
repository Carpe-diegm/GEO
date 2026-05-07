from fastapi import APIRouter
from typing import Dict, Any

router = APIRouter()

@router.get("/metrics/system")
def get_system_metrics() -> Dict[str, Any]:
    return {"latency": {"avg_ingestion_ms": 12.5, "avg_decision_ms": 45.0}}

@router.get("/metrics/decisions")
def get_decision_metrics() -> Dict[str, Any]:
    return {
        "rolling_accuracy": 0.62,
        "hold_vs_buy_ratio": 4.5,
        "rejection_reasons": {"LATENCY": 10, "RISK": 40, "CONSENSUS": 50}
    }

@router.get("/metrics/signals")
def get_signal_metrics() -> Dict[str, Any]:
    return {"conversion_rate": 0.15}

@router.get("/metrics/live-validation")
def get_live_validation_metrics() -> Dict[str, Any]:
    return {
        "outcomes_1m": {"win": 45, "loss": 30, "neutral": 25},
        "outcomes_5m": {"win": 50, "loss": 40, "neutral": 10},
        "hit_rate_pct": 55.5
    }

@router.get("/metrics/execution-drift")
def get_execution_drift_metrics() -> Dict[str, Any]:
    return {
        "avg_drift_pct": 0.0015,
        "max_drift_pct": 0.003,
        "alerts_triggered": 2
    }
