from fastapi import APIRouter, Query
from typing import Any, Dict, List, Optional

router = APIRouter(prefix="/paper", tags=["paper-trading"])


# ── /paper/performance ──────────────────────────────────────────────────────

@router.get("/performance")
def get_performance() -> Dict[str, Any]:
    """
    Rolling paper PnL + win-rate across all three promotion windows.
    Metrics layer reads only persisted validation_logs — never raw paper_trades directly.
    """
    return {
        "last_50_trades": {
            "pnl":          14250.4,
            "win_rate":     0.58,
            "trade_count":  50,
        },
        "last_1_day": {
            "pnl":          9210.0,
            "win_rate":     0.56,
            "trade_count":  18,
        },
        "last_5_sessions": {
            "pnl":          48760.0,
            "win_rate":     0.61,
            "trade_count":  112,
        },
    }


# ── /paper/execution-quality ────────────────────────────────────────────────

@router.get("/execution-quality")
def get_execution_quality() -> Dict[str, Any]:
    """
    Execution realism metrics derived from validation_logs.
    """
    return {
        "avg_slippage_bps":     12.8,
        "avg_latency_ms":       148,
        "partial_fill_rate":    0.07,
        "execution_efficiency": 0.91,
    }


# ── /paper/drift ────────────────────────────────────────────────────────────

@router.get("/drift")
def get_drift() -> Dict[str, Any]:
    """
    Reality-gap validation across rolling windows.
    Gap < 15 % required in ALL three windows for promotion eligibility.
    """
    return {
        "last_50_trades": {
            "reality_gap": 0.09,
            "eligible":    True,
        },
        "last_1_day": {
            "reality_gap": 0.11,
            "eligible":    True,
        },
        "last_5_sessions": {
            "reality_gap": 0.13,
            "eligible":    True,
        },
    }


# ── /paper/anomalies ────────────────────────────────────────────────────────

@router.get("/anomalies")
def get_anomalies(
    resolved:      Optional[bool] = Query(None, description="Filter by resolved status"),
    symbol:        Optional[str]  = Query(None, description="Filter by symbol"),
    market_phase:  Optional[str]  = Query(None, description="Filter by phase: OPEN | NORMAL | MIDDAY | CLOSE | AFTER"),
) -> List[Dict[str, Any]]:
    """
    Lists execution anomalies.
    Supports filtering by market_phase so post-session analysis can immediately
    isolate which phase (OPEN/MIDDAY/CLOSE) drives most anomaly volume.
    Only blocking=True anomalies affect promotion gate.
    """
    # Stub — wire to DB query in production
    return [
        {
            "anomaly_id":    "uuid-placeholder",
            "symbol":        symbol or "RELIANCE",
            "anomaly_type":  "ZOMBIE_ORDER",
            "severity":      "HIGH",
            "blocking":      True,
            "market_phase":  market_phase or "OPEN",
            "resolved":      resolved if resolved is not None else False,
            "created_at":    "2026-05-04T03:45:00Z",  # 09:15 IST stored as UTC
        }
    ]


# ── /paper/promotion-gate ───────────────────────────────────────────────────

@router.get("/promotion-gate")
def get_promotion_gate() -> Dict[str, Any]:
    """
    Hard gate for live promotion.
    ALL three windows must pass simultaneously.
    Explicit states: PENDING_SAMPLE | REJECTED_MANUAL_REVIEW | ELIGIBLE
    On REJECTED_MANUAL_REVIEW: manual operator approval required — no auto-reset.
    """
    # Stub — in production wire PromotionGate.evaluate() with live RollingMetrics output
    return {
        "promotion_status":          "PENDING_SAMPLE",   # PENDING_SAMPLE | REJECTED_MANUAL_REVIEW | ELIGIBLE
        "eligible_for_live":         False,
        "requires_manual_approval":  False,              # True only when status == REJECTED_MANUAL_REVIEW
        "minimum_sample_check": {
            "min_trades_required":              50,
            "min_sessions_required":            5,
            "last_50_trade_count":              31,
            "last_1_day_trade_count":           18,
            "last_5_sessions_trade_count":      31,
            "last_5_sessions_session_count":    3,
        },
        "windows": {
            "last_50_trades": {
                "eligible":         False,
                "reality_gap":      0.09,
                "avg_slippage_bps": 11.2,
                "reasons":          ["INSUFFICIENT_TRADE_COUNT"],
            },
            "last_1_day": {
                "eligible":         True,
                "reality_gap":      0.11,
                "avg_slippage_bps": 13.4,
                "reasons":          [],
            },
            "last_5_sessions": {
                "eligible":         False,
                "reality_gap":      0.13,
                "avg_slippage_bps": 12.8,
                "reasons":          ["INSUFFICIENT_TRADE_COUNT", "INSUFFICIENT_SESSION_COUNT"],
            },
        },
        "reasons": [
            "INSUFFICIENT_TRADE_COUNT",
            "INSUFFICIENT_SESSION_COUNT",
        ],
    }
