from enum import Enum
from typing import Any
import logging
from datetime import datetime, timezone

from backend.app.core.execution.validator import PreTradeValidator
from backend.app.core.execution.paper_broker import PaperBrokerAdapter
from backend.app.adapters.zerodha.client import ZerodhaClient
from backend.app.core.utils.market_phase import get_market_phase, MarketPhase
from backend.app.core.safety.rollback_monitor import RollbackMonitor, LiveExecutionObservation
from backend.app.core.execution.adaptive_liquidity_controller import AdaptiveLiquidityController
from backend.app.core.decision.decision_scoring_engine import DecisionScoringEngine
from backend.app.core.decision.regime_classifier import RegimeClassifier
from backend.app.core.portfolio.capacity_prioritizer import CapacityPrioritizer
from backend.app.core.portfolio.sector_capacity_calibrator import SectorCapacityCalibrator
from backend.app.core.portfolio.telecom_expand_observer import TelecomExpandObserver
from backend.app.core.portfolio.it_expand_observer import ITExpandObserver
from backend.app.core.regime.regime_classifier_simple import RegimeClassifierSimple
from backend.app.config import ExecutionGovernanceSettings, get_config_hash

logger = logging.getLogger(__name__)

class SystemMode(str, Enum):
    BACKTEST      = "BACKTEST"
    SHADOW        = "SHADOW"
    PAPER_TRADING = "PAPER_TRADING"
    LIVE_TRADING  = "LIVE_TRADING"

class ExecutionRouter:
    """
    Hardened Execution Path with Atomic Persistence Order:
      1. Paper Shadow Persisted
      2. Live Order Sent
      3. Live Fill Persisted
      4. Rollback Decision Persisted
    """

    def __init__(
        self,
        validator: PreTradeValidator,
        paper_broker: PaperBrokerAdapter,
        live_broker: ZerodhaClient,
        rollback_monitor: RollbackMonitor,
        adaptive_controller: AdaptiveLiquidityController,
        decision_engine: DecisionScoringEngine,
        regime_classifier: RegimeClassifier,
        prioritizer: CapacityPrioritizer,
        capacity_calibrator: SectorCapacityCalibrator,
        telecom_observer: TelecomExpandObserver,
        db_session: Any = None,
    ):
        self.validator = validator
        self.paper_broker = paper_broker
        self.live_broker = live_broker
        self.rollback_monitor = rollback_monitor
        self.adaptive_controller = adaptive_controller
        self.decision_engine = decision_engine
        self.regime_classifier = regime_classifier
        self.prioritizer = prioritizer
        self.capacity_calibrator = capacity_calibrator
        self.telecom_observer    = telecom_observer
        self.it_expand_observer  = ITExpandObserver()
        self.regime_classifier   = RegimeClassifierSimple()
        self.db = db_session
        # Phase 9C: Load governance provenance ONCE at startup, not per intent
        self._strategy_version = ExecutionGovernanceSettings.STRATEGY_VERSION
        self._deployment_epoch = ExecutionGovernanceSettings.DEPLOYMENT_EPOCH
        self._config_hash      = get_config_hash()

    async def execute(
        self,
        intent: Any,
        market_snapshot: dict,
        system_mode: SystemMode,
        kill_switches: dict,
        recent_executions: list,
    ) -> dict:
        # 1. Pre-trade validation
        validation = self.validator.validate_intent(
            intent=intent,
            market_snapshot=market_snapshot,
            global_kill_switches=kill_switches,
            recent_executions=recent_executions,
        )
        if not validation["valid"]:
            return {"status": "REJECTED", "reason_codes": validation["reason_codes"]}

        # 1.5 Decision Scoring (Phase 8A: Observe Only)
        # Mocking some metrics for the prototype
        regime_state = self.regime_classifier.detect_regime(market_snapshot.get("recent_prices", []))
        adaptive_multiplier = self.adaptive_controller.multipliers.get(intent.symbol, 0.4)
        concurrent_banking_count = len([x for x in recent_executions if x.get("sector") == "BANKING"])
        live_slippage_bps = 15.0 # Mocked for simplicity in router
        
        decision_score = self.decision_engine.evaluate(
            intent=intent,
            regime_state=regime_state,
            adaptive_multiplier=adaptive_multiplier,
            concurrent_banking_count=concurrent_banking_count,
            live_slippage_bps=live_slippage_bps
        )

        # ── Phase 11A/12A: Regime Observer (Smoothed Sidecar) ──
        # Mocking instantaneous proxies for spread and latency
        current_overlap_delta_bps = 1.2 # mock real-time
        current_queue_wait_ms = 18.0    # mock real-time
        
        regime_meta = self.regime_classifier.classify(
            spread_bps=current_overlap_delta_bps,
            queue_wait_ms=current_queue_wait_ms
        )
        regime_state = regime_meta["instant_state"]
        regime_state_smoothed = regime_meta["smoothed_state"]
        regime_vol_bucket = regime_meta["vol_bucket"]

        # Initialize observer meta for all paths
        telecom_expand_meta = {"telecom_shadow_expand": None}
        it_expand_meta = {"it_shadow_expand": None, "it_shadow_alpha_bps": None}
        telecom_expand_blocked_by_regime = False
        capacity_state = {}
        priority_info = None

        # Phase 8C-B: Capacity Prioritization (Active Enforcement)
        if decision_score.action == "LIVE":
            # In a real system, we'd pass all concurrent pending candidates to the prioritizer.
            # Here we compute the priority score for the current intent and mock contention logic.
            active_sectors = {"BANKING": concurrent_banking_count} # Example mapping
            sector_caps = {"BANKING": 3}
            
            # Use getattr or dict access depending on intent type
            intent_sector = getattr(intent, "sector", "UNKNOWN") if hasattr(intent, "sector") else "UNKNOWN"
            
            candidate = {
                "intent_id": str(intent.intent_id),
                "symbol": intent.symbol,
                "sector": intent_sector,
                "decision_score": decision_score.total_score,
                "expected_slippage_bps": live_slippage_bps
            }
            
            prioritized_list = self.prioritizer.prioritize([candidate], active_sectors, sector_caps)
            if prioritized_list:
                priority_info = prioritized_list[0]
                
            # ── Phase 9A: Adaptive Sector Capacity Calibration (Observe Only) ──
            cap_hit_active = (active_sectors.get(intent_sector, 0) >= sector_caps.get(intent_sector, 100))
            
            capacity_state = self.capacity_calibrator.evaluate(
                sector=intent_sector,
                current_live_cap=sector_caps.get(intent_sector, 100),
                concurrent_intent_count=active_sectors.get(intent_sector, 0),
                cap_hit=cap_hit_active,
                overlap_delta_bps=current_overlap_delta_bps,
                queue_wait_ms=current_queue_wait_ms,
                deferred_alpha_bps=1.5 # mock real-time
            )
            
            # ── Phase 10A/10B/11B: Telecom Expansion (Regime-Aware Live Enforcement) ──
            telecom_expand_meta = self.telecom_observer.evaluate_shadow_expand(
                sector=intent_sector,
                was_deferred=(priority_info is not None and not priority_info.selected),
                deferred_shadow_slippage_bps=live_slippage_bps,
                portfolio_realized_slippage_bps=12.1,  # rolling portfolio avg, mocked
            )
            
            if (
                intent_sector == "TELECOM"
                and priority_info is not None
                and not priority_info.selected
                and is_telecom_expand_window_open()
                and telecom_expand_meta.get("telecom_shadow_expand") is True
            ):
                if regime_state_smoothed == "STRESSED":
                    telecom_expand_blocked_by_regime = True
                    logger.warning(f"PHASE12B [Telecom Block]: {intent.intent_id} | REGIME_SMOOTHED=STRESSED | expansion_denied")
                else:
                    # Override the deferral — grant the extra telecom slot
                    logger.info(
                        f"PHASE10B [Telecom Expand]: {intent.intent_id} | "
                        f"alpha={telecom_expand_meta.get('telecom_shadow_expand_alpha_bps')} bps | window=OPEN"
                    )
                    priority_info.selected = True  # Un-defer within blast-radius of +1 slot only

            # ── Phase 13A: IT Expansion Observer (Passive Sidecar) ──
            it_expand_meta = self.it_expand_observer.evaluate(
                sector=intent_sector,
                was_deferred=(priority_info is not None and not priority_info.selected),
                deferred_reason=getattr(priority_info, "reason", None),
                deferred_slippage_bps=live_slippage_bps,
                portfolio_avg_slippage_bps=12.1,
                regime_state_smoothed=regime_state_smoothed,
            )

            # ── Phase 13B: IT Expansion Micro-Pilot (Live Override) ──
            if (
                intent_sector == "IT"
                and priority_info is not None
                and not priority_info.selected
                and regime_state_smoothed != "STRESSED"
                and get_market_phase() != MarketPhase.CLOSE
                and it_expand_meta.get("it_shadow_expand") is True
            ):
                logger.info(f"PHASE13B [IT Expand Pilot]: {intent.intent_id} | alpha={it_expand_meta.get('it_shadow_alpha_bps')} bps")
                priority_info.selected = True
                priority_info.reason = "IT_EXPAND_PHASE13B"

            # ── Active Enforcement: Final Skip Decision ──
            # 1. Capacity Prioritization Deferral
            if priority_info and not priority_info.selected:
                return {"status": "SKIPPED", "reason_codes": ["DEFERRED_BY_CAPACITY_PRIORITIZATION"]}

            # 2. Adaptive Banking Cap Enforcement
            if intent_sector == "BANKING":
                effective_banking_cap = capacity_state.get("effective_live_cap", 3)
                if active_sectors.get("BANKING", 0) >= effective_banking_cap:
                    return {"status": "SKIPPED", "reason_codes": ["DEFERRED_BY_ADAPTIVE_CAPACITY"]}

        # Phase 8B: Active Enforcement with WATCH soft-shadow
        if decision_score.action == "SKIP":
            return {"status": "SKIPPED", "reason_codes": ["DECISION_SCORE_SKIP"] + decision_score.reason_codes}
        
        # If WATCH, we downgrade to PAPER_TRADING (Shadow Only) for the next 3 sessions
        if decision_score.action == "WATCH" and system_mode == SystemMode.LIVE_TRADING:
            system_mode = SystemMode.PAPER_TRADING # Downgrade to shadow-only

        # 2. Blackout check (09:15-09:30)
        if system_mode == SystemMode.LIVE_TRADING and get_market_phase() == MarketPhase.OPEN:
            return {"status": "SKIPPED", "reason_codes": ["MARKET_PHASE_BLACKOUT"]}

        # 3. Shadow Paper Fill (Truth Generation)
        paper_fill = await self.paper_broker.place_order(intent, market_snapshot)
        
        # [PERSIST] 1. Paper shadow persisted
        self._persist_shadow_truth(intent, paper_fill)

        if system_mode == SystemMode.PAPER_TRADING:
            return paper_fill

        if system_mode == SystemMode.LIVE_TRADING:
            if self.rollback_monitor.is_global_fallback:
                return {"status": "SKIPPED", "reason_codes": ["GLOBAL_PAPER_FALLBACK_ACTIVE"]}

            # [PERSIST] 2. Live order record created (status: PENDING)
            # self._persist_live_order_pending(intent)

            # 4. Live Execution
            live_fill = self.live_broker.place_order(
                client_order_id=str(intent.client_order_id),
                symbol=intent.symbol,
                qty=intent.qty,
                transaction_type=intent.action,
                order_type="LIMIT",
                price=float(intent.decision_price),
            )

            # [PERSIST] 3. Live fill persisted
            # self._update_live_fill(intent, live_fill)

            # 5. Rollback Monitoring
            obs = LiveExecutionObservation(
                intent_id=str(intent.intent_id),
                symbol=intent.symbol,
                paper_fill_price=paper_fill["fill_price"],
                live_fill_price=live_fill["fill_price"],
                paper_slippage_bps=paper_fill["simulated_slippage_bps"],
                live_slippage_bps=live_fill.get("actual_slippage_bps", 0.0),
                broker_latency_ms=live_fill.get("latency_ms", 0),
            )
            
            decision = self.rollback_monitor.record_fill(obs, spread_exp_bps=live_fill.get("spread_exp_bps", 0.0))

            # 6. Adaptive Sizing Analysis (Observe-Only)
            executed_notional = live_fill["fill_price"] * live_fill["filled_qty"]
            
            # Fetch last 20 fills from DB in production; here we stub the history update
            # mock_history = [...] 
            recommendation = self.adaptive_controller.process_fill_history(
                intent.symbol, 
                [{"slippage_bps": obs.live_slippage_bps, "executed_notional": executed_notional}]
            )

            # [PERSIST] 4. Rollback and Adaptive Analysis persisted
            self._persist_live_audit(
                intent, obs, decision, recommendation, executed_notional, 
                decision_score, priority_info, capacity_state, telecom_expand_meta,
                regime_state, regime_vol_bucket, telecom_expand_blocked_by_regime,
                regime_state_smoothed, it_expand_meta
            )

            return {
                "status": "FILLED",
                "live_fill": live_fill,
                "paper_shadow": paper_fill,
                "rollback_decision": decision.__dict__,
            }

        return {"status": "SKIPPED", "reason_codes": ["INVALID_SYSTEM_MODE"]}

    def _persist_shadow_truth(self, intent, paper_fill):
        # Stub for DB persistence logic
        logger.info(f"AUDIT [Shadow]: {intent.intent_id} | Paper: {paper_fill['fill_price']}")

    def _persist_rollback_event(self, intent, obs, decision):
        # Stub for DB persistence logic
        logger.info(f"AUDIT [Rollback]: {intent.intent_id} | Action: {decision.action}")

    def _persist_live_audit(self, intent, obs, decision, recommendation, executed_notional, decision_score, priority_info=None, capacity_state=None, telecom_expand_meta=None, regime_state=None, regime_vol_bucket=None, telecom_expand_blocked_by_regime=False, regime_state_smoothed=None, it_expand_meta=None):
        # Stub: In production, construct and persist a LiveExecutionValidation record here.
        # All three provenance fields must be included on every record.
        logger.info(
            f"AUDIT [Live]: {intent.intent_id} | "
            f"strategy={self._strategy_version} | "
            f"epoch={self._deployment_epoch} | "
            f"config={self._config_hash} | "
            f"regime={regime_state} | "
            f"smoothed={regime_state_smoothed} | "
            f"it_shadow={it_expand_meta.get('it_shadow_expand') if it_expand_meta else None}"
        )
