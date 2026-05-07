from typing import List, Dict, Any
from datetime import datetime, timezone
import uuid
import hashlib
import json
from backend.app.core.observability.drift import DriftDetector
from backend.app.core.observability.calibration import ConfidenceCalibrator
from backend.app.core.live.shadow_execution import ShadowExecutionEngine

ENGINE_VERSION = "v1.1"
INDICATOR_VERSION = "v1.0"
STRATEGY_VERSION = "v1.0"

DECISION_COOLDOWN_SECONDS = 300
MIN_CONFIDENCE_TO_ACT = 0.6
RECOVERY_CONFIRMATION_CYCLES = 3

_cooldowns: Dict[str, datetime] = {}
_system_state_history: Dict[str, List[bool]] = {}

class DecisionEngine:
    @staticmethod
    def _is_cooldown_active(symbol: str, timeframe: str, current_time: datetime) -> bool:
        key = f"{symbol}_{timeframe}"
        if key in _cooldowns:
            elapsed = (current_time - _cooldowns[key]).total_seconds()
            if elapsed < DECISION_COOLDOWN_SECONDS:
                return True
        return False

    @staticmethod
    def _set_cooldown(symbol: str, timeframe: str, current_time: datetime):
        _cooldowns[f"{symbol}_{timeframe}"] = current_time

    @staticmethod
    def _update_system_recovery(symbol: str, is_valid_cycle: bool) -> bool:
        if symbol not in _system_state_history:
            _system_state_history[symbol] = []
        
        history = _system_state_history[symbol]
        history.append(is_valid_cycle)
        if len(history) > RECOVERY_CONFIRMATION_CYCLES:
            history.pop(0)
            
        return all(history) and len(history) == RECOVERY_CONFIRMATION_CYCLES

    @staticmethod
    def compute_decision(
        symbol: str, 
        timeframe: str,
        signals: List[Dict[str, Any]], 
        regime: Dict[str, Any], 
        risk_profile: Dict[str, Any],
        circuit_breaker_state: Dict[str, Any],
        decision_latency_ms: float,
        news_impact: float = 0.0,
        portfolio_snapshot: Dict[str, Any] = None,
        raw_feature_ref: int = None,
        raw_event_ids: List[str] = None
    ) -> Dict[str, Any]:
        current_time = datetime.now(timezone.utc)
        
        # 0. Hash Inputs for Replay Immubability
        hash_input = json.dumps({
            "symbol": symbol,
            "feature_ref": raw_feature_ref,
            "event_ids": raw_event_ids,
            "portfolio": portfolio_snapshot,
            "signals": signals
        }, sort_keys=True).encode("utf-8")
        decision_input_hash = hashlib.sha256(hash_input).hexdigest()

        # 1. HARD Latency Check
        if decision_latency_ms > 3000.0:
            return DecisionEngine._format_output(symbol, "HOLD", 0.0, ["LATENCY_FORCE_HOLD"], decision_input_hash)

        # 2. Drift Check
        drift_state = DriftDetector.evaluate_drift(symbol)
        if drift_state["restrict_trades"]:
            return DecisionEngine._format_output(symbol, "HOLD", 0.0, ["DRIFT_HIGH_RESTRICT"], decision_input_hash)

        # 3. Rule 6: Full System Consensus Check (No Trade Without Consensus)
        consensus_valid = True
        consensus_reasons = []

        if not circuit_breaker_state.get("allowed", True):
            consensus_valid = False
            consensus_reasons.append(circuit_breaker_state.get("reason_code", "CIRCUIT_BREAKER"))
            
        if not risk_profile.get("allowed", False):
            consensus_valid = False
            consensus_reasons.append(f"RISK_REJECTED: {risk_profile.get('reason', '')}")
            
        if not consensus_valid:
            return DecisionEngine._format_output(symbol, "HOLD", 0.0, consensus_reasons, decision_input_hash)

        # 4. Cooldown
        if DecisionEngine._is_cooldown_active(symbol, timeframe, current_time):
            return DecisionEngine._format_output(symbol, "HOLD", 0.0, ["COOLDOWN_ACTIVE"], decision_input_hash)

        action = "HOLD"
        reason_codes = ["CONSENSUS_REACHED"]

        # Filter valid signals by Quality Score
        valid_signals = [s for s in signals if s.get("quality_score", 0) >= 0.4 and s.get("active", True)]
        bullish_strength = sum(s["strength"] for s in valid_signals if "bullish" in s.get("type", ""))
        bearish_strength = sum(s["strength"] for s in valid_signals if "bearish" in s.get("type", ""))

        base_confidence = 0.0
        
        if bullish_strength > bearish_strength:
            action = "BUY"
            base_confidence = min(bullish_strength, 1.0)
        elif bearish_strength > bullish_strength:
            action = "SELL"
            base_confidence = min(bearish_strength, 1.0)
        else:
            reason_codes.append("NO_CLEAR_SIGNAL_EDGE")

        # 5. Regime Integration & Latency Confidence Reduction
        if regime.get("regime") == "UNCERTAIN":
            base_confidence *= 0.7
            reason_codes.append("REGIME_UNCERTAIN_PENALTY")
            
        if decision_latency_ms >= 1000.0:
            base_confidence *= 0.8
            reason_codes.append("LATENCY_PENALTY")
            
        if drift_state["penalty_pct"] > 0:
            base_confidence *= (1.0 - drift_state["penalty_pct"])
            reason_codes.append("DRIFT_PENALTY")

        final_confidence = (0.7 * base_confidence) + (0.3 * news_impact)
        final_confidence = ConfidenceCalibrator.apply_calibration(final_confidence, "STABLE")

        # 6. Confidence Floor
        if final_confidence < MIN_CONFIDENCE_TO_ACT:
            action = "HOLD"
            reason_codes.append("CONFIDENCE_TOO_LOW")

        if action != "HOLD":
            DecisionEngine._set_cooldown(symbol, timeframe, current_time)

        final_decision = DecisionEngine._format_output(symbol, action, final_confidence, reason_codes, decision_input_hash)
        
        # Phase 4.5: Shadow Execution Hook (Fire and Forget)
        if action in ["BUY", "SELL"]:
            try:
                shadow = ShadowExecutionEngine()
                shadow_result = shadow.simulate_live_fill(final_decision, injected_latency_ms=decision_latency_ms)
                # In production, dispatch this to a Celery worker to track drift and log to DB
            except Exception as e:
                pass # Shadow failure should never block decision loop

        return final_decision

    @staticmethod
    def _format_output(symbol, action, confidence, reason_codes, decision_input_hash, system_state="OK"):
        return {
            "decision_id": str(uuid.uuid4()),
            "symbol": symbol,
            "action": action,
            "confidence": round(confidence, 3),
            "reason_codes": reason_codes,
            "decision_input_hash": decision_input_hash,
            "system_state": system_state,
            "engine_version": ENGINE_VERSION,
            "indicator_version": INDICATOR_VERSION,
            "strategy_version": STRATEGY_VERSION,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
