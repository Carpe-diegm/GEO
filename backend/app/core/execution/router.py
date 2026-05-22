from enum import Enum
from typing import Any
import logging
from collections import deque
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
from backend.app.core.portfolio.telecom_expand_observer import TelecomExpandObserver, is_telecom_expand_window_open
from backend.app.core.portfolio.it_expand_observer import ITExpandObserver
from backend.app.core.portfolio.sector_observer_manager import SectorObserverManager
from backend.app.core.regime.regime_classifier_simple import RegimeClassifierSimple
from backend.app.config import ExecutionGovernanceSettings, get_config_hash
from backend.app.core.portfolio.portfolio_manager import PortfolioManager
from backend.app.core.portfolio.weight_calculator import WeightCalculator
from backend.app.models.allocation import AllocationPlan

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
        portfolio_manager: PortfolioManager = None,
        weight_calculator: type = None,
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
        self.sector_observer_manager = SectorObserverManager.default(
            telecom_observer=self.telecom_observer,
            it_observer=self.it_expand_observer,
        )
        self.regime_observer     = RegimeClassifierSimple()
        self.portfolio_manager   = portfolio_manager
        self.weight_calculator   = weight_calculator or WeightCalculator
        self.db = db_session
        # Phase 9C: Load governance provenance ONCE at startup, not per intent
        self._strategy_version = ExecutionGovernanceSettings.STRATEGY_VERSION
        self._deployment_epoch = ExecutionGovernanceSettings.DEPLOYMENT_EPOCH
        self._config_hash      = get_config_hash()
        self._recent_fill_slippage_bps = deque(maxlen=10)
        self._recent_expansion_slot_owners = deque(maxlen=20)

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
        
        regime_meta = self.regime_observer.classify(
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
        expansion_slot_taken = False
        expansion_slot_owner = None
        suppression_contention_event = False
        suppression_applied = False
        global_confidence_suppression_enabled = False
        suppression_threshold_bps = 0.5
        suppression_alpha_forgone_bps = 0.0
        suppression_slippage_budget_saved_bps = 0.0
        suppression_net_tradeoff_bps = 0.0
        captured_alpha_bps = 0.0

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
            
            # ── Phase 10A/10B/11B: Sector Expansion Observation ──
            telecom_expand_meta = self.sector_observer_manager.evaluate_deferred_sector(
                sector=intent_sector,
                was_deferred=(priority_info is not None and not priority_info.selected),
                deferred_shadow_slippage_bps=live_slippage_bps,
                portfolio_realized_slippage_bps=12.1,  # rolling portfolio avg, mocked
                regime_state_smoothed=regime_state_smoothed,
            )
            
            # ── Phase 15B: Unified Alpha-Based Expansion Selection ──
            # Step 1: Fetch normalized shadow signals from configured sector observers
            expansion_signals = self.sector_observer_manager.evaluate_expansion_candidates(
                live_slippage_bps=live_slippage_bps,
                portfolio_avg_slippage_bps=12.1,
                regime_state_smoothed=regime_state_smoothed,
                telecom_expand_window_open=is_telecom_expand_window_open(),
                market_phase=get_market_phase(),
            )
            telecom_signal = expansion_signals["TELECOM"]
            it_signal = expansion_signals["IT"]
            telecom_shadow_meta = telecom_signal.meta
            it_shadow_meta = it_signal.meta
            it_expand_meta = it_shadow_meta

            # Step 2: Determine Eligibility from sector metadata gates
            telecom_eligible = telecom_signal.eligible
            it_eligible = it_signal.eligible

            # Step 3: Winner Selection (Ranking)
            winner = None
            winner_alpha = 0.0
            runner_up_alpha = 0.0

            if telecom_eligible and it_eligible:
                suppression_contention_event = True
                t_alpha = telecom_signal.alpha_bps
                i_alpha = it_signal.alpha_bps
                if t_alpha >= i_alpha:
                    winner = "TELECOM"
                    winner_alpha = t_alpha
                    runner_up_alpha = i_alpha
                else:
                    winner = "IT"
                    winner_alpha = i_alpha
                    runner_up_alpha = t_alpha

                # ── Phase 17A Production Candidate ──
                # Phase 16F showed global low-gap suppression destroys NORMAL-regime alpha.
                # Keep confidence telemetry, but do not suppress unless research promotes a scoped gate.
                if (
                    global_confidence_suppression_enabled
                    and abs(winner_alpha - runner_up_alpha) < suppression_threshold_bps
                ):
                    suppression_applied = True
                    suppression_alpha_forgone_bps = winner_alpha
                    suppression_slippage_budget_saved_bps = max(live_slippage_bps - 12.1, 0.0)
                    suppression_net_tradeoff_bps = (
                        suppression_slippage_budget_saved_bps - suppression_alpha_forgone_bps
                    )
                    logger.info(
                        "PHASE16C [Suppress]: Low Confidence Contention | "
                        f"Gap={abs(winner_alpha - runner_up_alpha):.2f} < {suppression_threshold_bps}"
                    )
                    winner = None
                elif abs(winner_alpha - runner_up_alpha) < suppression_threshold_bps:
                    logger.info(
                        "PHASE17A [SuppressionOff]: Low Confidence Contention Observed | "
                        f"Gap={abs(winner_alpha - runner_up_alpha):.2f} < {suppression_threshold_bps}"
                    )
            elif telecom_eligible:
                winner = "TELECOM"
                winner_alpha = telecom_signal.alpha_bps
                runner_up_alpha = 0.0
            elif it_eligible:
                winner = "IT"
                winner_alpha = it_signal.alpha_bps
                runner_up_alpha = 0.0

            # Step 3.5: Confidence Telemetry (Phase 16B)
            alpha_gap = abs(winner_alpha - runner_up_alpha) if (winner or suppression_applied) else None
            confidence_bucket = None
            if alpha_gap is not None:
                if alpha_gap < suppression_threshold_bps:
                    confidence_bucket = "LOW"
                elif alpha_gap <= 1.5:
                    confidence_bucket = "MEDIUM"
                else:
                    confidence_bucket = "HIGH"

            # Step 4: Authority Override (Only if intent sector matches the portfolio winner)
            if (winner == "TELECOM" and intent_sector == "TELECOM" 
                and priority_info is not None and not priority_info.selected):
                logger.info(f"PHASE15B [Telecom Win]: {intent.intent_id} | alpha={telecom_shadow_meta.get('telecom_shadow_expand_alpha_bps')}")
                priority_info.selected = True
                expansion_slot_taken = True
                expansion_slot_owner = "TELECOM"
                captured_alpha_bps = telecom_shadow_meta.get("telecom_shadow_expand_alpha_bps") or 0.0
            elif (winner == "IT" and intent_sector == "IT" 
                  and priority_info is not None and not priority_info.selected):
                logger.info(f"PHASE15B [IT Win]: {intent.intent_id} | alpha={it_shadow_meta.get('it_shadow_alpha_bps')}")
                priority_info.selected = True
                priority_info.reason = "IT_EXPAND_PHASE15B"
                expansion_slot_taken = True
                expansion_slot_owner = "IT"
                captured_alpha_bps = it_shadow_meta.get("it_shadow_alpha_bps") or 0.0

            # ── Phase 14A: Portfolio Interaction Telemetry (Pre-Fill) ──
            # Banking contraction is active if the calibrator reduced the cap to 2
            banking_contracted = capacity_state.get("effective_live_cap") == 2
            telecom_expanded = telecom_shadow_meta.get("telecom_shadow_expand") is True
            it_expanded = it_shadow_meta.get("it_shadow_expand") is True

            adaptive_snapshot = f"B{int(banking_contracted)}_T{int(telecom_expanded)}_I{int(it_expanded)}"
            adaptive_concurrency = int(banking_contracted) + int(telecom_expanded) + int(it_expanded)

            # ── Phase 14C: Expansion Selection Quality (Pre-Fill) ──
            telecom_potential_alpha = telecom_shadow_meta.get("telecom_shadow_expand_alpha_bps")
            it_potential_alpha = it_shadow_meta.get("it_shadow_alpha_bps")
            selection_efficiency_flag = None
            
            if telecom_expanded and it_expanded:
                if expansion_slot_owner == "TELECOM":
                    selection_efficiency_flag = (telecom_potential_alpha or 0) >= (it_potential_alpha or 0)
                elif expansion_slot_owner == "IT":
                    selection_efficiency_flag = (it_potential_alpha or 0) >= (telecom_potential_alpha or 0)

            # ── Phase 15A: Alpha-Based Selection (Observer) ──
            hypothetical_alpha_winner = None
            potential_alpha_diff = None
            if telecom_expanded and it_expanded:
                t_alpha = telecom_potential_alpha or 0
                i_alpha = it_potential_alpha or 0
                hypothetical_alpha_winner = "TELECOM" if t_alpha >= i_alpha else "IT"
                potential_alpha_diff = abs(t_alpha - i_alpha)

            # ── Active Enforcement: Final Skip Decision ──
            # 1. Capacity Prioritization Deferral
            if priority_info and not priority_info.selected:
                self._persist_allocation_tradeoff_audit(
                    intent=intent,
                    regime_state=regime_state,
                    regime_state_smoothed=regime_state_smoothed,
                    expansion_slot_owner=expansion_slot_owner,
                    captured_alpha_bps=captured_alpha_bps,
                    suppression_contention_event=suppression_contention_event,
                    suppression_applied=suppression_applied,
                    suppression_threshold_bps=suppression_threshold_bps,
                    suppression_alpha_forgone_bps=suppression_alpha_forgone_bps,
                    suppression_slippage_budget_saved_bps=suppression_slippage_budget_saved_bps,
                    suppression_net_tradeoff_bps=suppression_net_tradeoff_bps,
                    alpha_gap=alpha_gap,
                    confidence_bucket=confidence_bucket,
                )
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

        # Phase 23: Generate AllocationPlan
        allocation_plan = None
        if self.portfolio_manager and winner:
            snapshot = self.portfolio_manager.generate_snapshot()
            
            final_weight, derivation_tree = self.weight_calculator.calculate_weight(
                sector=winner,
                alpha_gap=alpha_gap or 0.0,
                confidence_bucket=confidence_bucket or "MEDIUM",
                regime_state=regime_state,
                liquidity_profile=1.0 # default for now
            )
            
            scaled_by_invariant = False
            # Check Invariants
            total_exposure = snapshot.total_exposure_pct
            if total_exposure + final_weight > self.portfolio_manager.max_total_exposure_pct:
                final_weight = self.portfolio_manager.max_total_exposure_pct - total_exposure
                scaled_by_invariant = True
                
            sector_cap = self.portfolio_manager.sector_caps_pct.get(winner, 1.0)
            sector_exposure = snapshot.sector_exposures_pct.get(winner, 0.0)
            if sector_exposure + final_weight > sector_cap:
                final_weight = min(final_weight, sector_cap - sector_exposure)
                scaled_by_invariant = True
                
            final_weight = max(0.0, final_weight)
            proposed_capital = final_weight * snapshot.total_capital_usd
            
            allocation_plan = AllocationPlan(
                intent_id=str(intent.intent_id),
                symbol=intent.symbol,
                sector=winner,
                proposed_weight_pct=final_weight,
                proposed_capital_usd=proposed_capital,
                portfolio_snapshot_id=snapshot.snapshot_id,
                allocator_version=self._strategy_version,
                risk_budget_pct=1.0, # Placeholder
                normalized_confidence=derivation_tree.get("confidence_multiplier", 1.0),
                allocation_reasoning=derivation_tree,
                liquidity_constraint_applied=derivation_tree.get("liquidity_multiplier", 1.0) < 1.0,
                scaled_by_invariant=scaled_by_invariant
            )
            
            if proposed_capital > 0 and not self.portfolio_manager.reserve_capital(allocation_plan.plan_id, winner, proposed_capital):
                return {"status": "SKIPPED", "reason_codes": ["INSUFFICIENT_CASH"]}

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
            recent_fill_slippage, fill_health_state = self._observe_fill_health(obs.live_slippage_bps)
            expansion_recency = self._observe_expansion_recency(expansion_slot_owner)

            # 6. Adaptive Sizing Analysis (Observe-Only)
            executed_notional = live_fill["fill_price"] * live_fill["filled_qty"]
            
            # Fetch last 20 fills from DB in production; here we stub the history update
            # mock_history = [...] 
            recommendation = self.adaptive_controller.process_fill_history(
                intent.symbol, 
                [{"slippage_bps": obs.live_slippage_bps, "executed_notional": executed_notional}]
            )

            # ── Phase 14A: Portfolio Interaction Telemetry (Post-Fill) ──
            portfolio_baseline_bps = 12.1
            adaptive_interference_flag = (
                adaptive_concurrency >= 2
                and obs.live_slippage_bps > portfolio_baseline_bps
            )

            # [PERSIST] 4. Rollback and Adaptive Analysis persisted
            self._persist_live_audit(
                intent, obs, decision, recommendation, executed_notional, 
                decision_score, priority_info, capacity_state, telecom_expand_meta,
                regime_state, regime_vol_bucket, telecom_expand_blocked_by_regime,
                regime_state_smoothed, it_expand_meta,
                adaptive_snapshot, adaptive_concurrency, adaptive_interference_flag,
                expansion_slot_owner, telecom_potential_alpha, it_potential_alpha,
                selection_efficiency_flag, hypothetical_alpha_winner, potential_alpha_diff,
                winner_alpha, runner_up_alpha, alpha_gap, confidence_bucket,
                suppression_contention_event, suppression_applied, suppression_threshold_bps,
                suppression_alpha_forgone_bps, suppression_slippage_budget_saved_bps,
                suppression_net_tradeoff_bps, captured_alpha_bps,
                recent_fill_slippage, fill_health_state,
                expansion_recency["window"],
                expansion_recency["telecom_wins"],
                expansion_recency["it_wins"],
                expansion_recency["telecom_share_pct"],
                expansion_recency["it_share_pct"]
            )

            res = {
                "status": "PROPOSED" if allocation_plan else "FILLED",
                "live_fill": live_fill,
                "paper_shadow": paper_fill,
                "rollback_decision": decision.__dict__,
            }
            if allocation_plan:
                res["allocation_plan"] = allocation_plan.__dict__
            return res

        return {"status": "SKIPPED", "reason_codes": ["INVALID_SYSTEM_MODE"]}

    def _persist_shadow_truth(self, intent, paper_fill):
        # Stub for DB persistence logic
        logger.info(f"AUDIT [Shadow]: {intent.intent_id} | Paper: {paper_fill['fill_price']}")

    def _persist_rollback_event(self, intent, obs, decision):
        # Stub for DB persistence logic
        logger.info(f"AUDIT [Rollback]: {intent.intent_id} | Action: {decision.action}")

    def _observe_fill_health(self, live_slippage_bps):
        self._recent_fill_slippage_bps.append(float(live_slippage_bps))
        recent_fill_slippage = sum(self._recent_fill_slippage_bps) / len(self._recent_fill_slippage_bps)

        if recent_fill_slippage <= 12.4:
            fill_health_state = "HEALTHY"
        elif recent_fill_slippage <= 12.9:
            fill_health_state = "SOFT"
        else:
            fill_health_state = "DEGRADED"

        return round(recent_fill_slippage, 4), fill_health_state

    def _observe_expansion_recency(self, expansion_slot_owner):
        if expansion_slot_owner in {"TELECOM", "IT"}:
            self._recent_expansion_slot_owners.append(expansion_slot_owner)

        window = len(self._recent_expansion_slot_owners)
        telecom_wins = self._recent_expansion_slot_owners.count("TELECOM")
        it_wins = self._recent_expansion_slot_owners.count("IT")
        telecom_share_pct = (telecom_wins / window * 100.0) if window else 0.0
        it_share_pct = (it_wins / window * 100.0) if window else 0.0

        return {
            "window": window,
            "telecom_wins": telecom_wins,
            "it_wins": it_wins,
            "telecom_share_pct": round(telecom_share_pct, 2),
            "it_share_pct": round(it_share_pct, 2),
        }

    def _persist_live_audit(self, intent, obs, decision, recommendation, executed_notional, decision_score, priority_info=None, capacity_state=None, telecom_expand_meta=None, regime_state=None, regime_vol_bucket=None, telecom_expand_blocked_by_regime=False, regime_state_smoothed=None, it_expand_meta=None, adaptive_snapshot=None, adaptive_concurrency=None, adaptive_interference_flag=None, expansion_slot_owner=None, telecom_potential_alpha=None, it_potential_alpha=None, selection_efficiency_flag=None, hypothetical_alpha_winner=None, potential_alpha_diff=None, winner_alpha=None, runner_up_alpha=None, alpha_gap=None, confidence_bucket=None, suppression_contention_event=False, suppression_applied=False, suppression_threshold_bps=0.5, suppression_alpha_forgone_bps=0.0, suppression_slippage_budget_saved_bps=0.0, suppression_net_tradeoff_bps=0.0, captured_alpha_bps=0.0, recent_fill_slippage=None, fill_health_state=None, expansion_recency_window=None, expansion_recency_telecom_wins=None, expansion_recency_it_wins=None, expansion_recency_telecom_share_pct=None, expansion_recency_it_share_pct=None):
        # Stub: In production, construct and persist a LiveExecutionValidation record here.
        # All three provenance fields must be included on every record.
        logger.info(
            f"AUDIT [Live]: {intent.intent_id} | "
            f"strategy={self._strategy_version} | "
            f"epoch={self._deployment_epoch} | "
            f"config={self._config_hash} | "
            f"regime={regime_state} | "
            f"smoothed={regime_state_smoothed} | "
            f"it_shadow={it_expand_meta.get('it_shadow_expand') if it_expand_meta else None} | "
            f"snapshot={adaptive_snapshot} | "
            f"concurrency={adaptive_concurrency} | "
            f"interference={adaptive_interference_flag} | "
            f"exp_owner={expansion_slot_owner} | "
            f"eff={selection_efficiency_flag} | "
            f"conf={confidence_bucket} | "
            f"gap={alpha_gap} | "
            f"win_a={winner_alpha} | "
            f"run_a={runner_up_alpha} | "
            f"captured_a={captured_alpha_bps} | "
            f"suppress={suppression_applied} | "
            f"suppress_forgone={suppression_alpha_forgone_bps} | "
            f"suppress_saved={suppression_slippage_budget_saved_bps} | "
            f"suppress_net={suppression_net_tradeoff_bps} | "
            f"recent_fill_slip={recent_fill_slippage} | "
            f"fill_health={fill_health_state} | "
            f"exp_recent_n={expansion_recency_window} | "
            f"exp_recent_t={expansion_recency_telecom_wins} | "
            f"exp_recent_i={expansion_recency_it_wins} | "
            f"exp_recent_t_pct={expansion_recency_telecom_share_pct} | "
            f"exp_recent_i_pct={expansion_recency_it_share_pct}"
        )

    def _persist_allocation_tradeoff_audit(
        self,
        intent,
        regime_state=None,
        regime_state_smoothed=None,
        expansion_slot_owner=None,
        captured_alpha_bps=0.0,
        suppression_contention_event=False,
        suppression_applied=False,
        suppression_threshold_bps=0.5,
        suppression_alpha_forgone_bps=0.0,
        suppression_slippage_budget_saved_bps=0.0,
        suppression_net_tradeoff_bps=0.0,
        alpha_gap=None,
        confidence_bucket=None,
    ):
        # Observe-only sidecar for skipped allocation decisions that never reach live-fill audit rows.
        logger.info(
            f"AUDIT [AllocationTradeoff]: {intent.intent_id} | "
            f"regime={regime_state} | "
            f"smoothed={regime_state_smoothed} | "
            f"exp_owner={expansion_slot_owner} | "
            f"captured_a={captured_alpha_bps} | "
            f"contention={suppression_contention_event} | "
            f"suppress={suppression_applied} | "
            f"threshold={suppression_threshold_bps} | "
            f"conf={confidence_bucket} | "
            f"gap={alpha_gap} | "
            f"suppress_forgone={suppression_alpha_forgone_bps} | "
            f"suppress_saved={suppression_slippage_budget_saved_bps} | "
            f"suppress_net={suppression_net_tradeoff_bps}"
        )
