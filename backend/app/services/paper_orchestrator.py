class PaperOrchestrator:

    def __init__(self, decision_engine, paper_engine, validator, metrics, scenario_injector=None):
        self.decision_engine = decision_engine
        self.paper_engine = paper_engine
        self.validator = validator
        self.metrics = metrics
        self.scenario_injector = scenario_injector

    def process_tick(self, market_data, scenario=None):
        # 0. Inject Chaos Before Decision
        if self.scenario_injector and scenario:
            market_data = self.scenario_injector.inject(market_data, scenario)

        # 1. Generate decision
        decision = self.decision_engine.compute_decision(market_data.get("symbol"))

        if getattr(decision, "action", "HOLD") == "HOLD" and not isinstance(decision, dict):
            # Also handle dict stubs for testing
            return None
            
        if isinstance(decision, dict) and decision.get("action", "HOLD") == "HOLD":
            return None

        # 2. Simulate execution
        fill = self.paper_engine.simulate_execution(decision, market_data)

        # 3. Validate execution realism
        validation = self.validator.validate_execution(decision, fill)

        # 4. Apply feedback
        self._apply_feedback(validation, decision)

        # 5. Slippage learning hook
        if hasattr(self.paper_engine, 'slippage_model'):
            predicted_slippage = getattr(fill, "slippage", fill.get("slippage", 0.0) if isinstance(fill, dict) else 0.0)
            actual_slippage = predicted_slippage # In a real live loop, actual comes from broker
            self.paper_engine.slippage_model.update(predicted_slippage, actual_slippage)

        return {
            "decision": decision,
            "fill": fill,
            "validation": validation
        }

    def _apply_feedback(self, validation, decision):
        if not validation.get("valid", True):
            if isinstance(decision, dict):
                decision["action"] = "HOLD"
            else:
                decision.action = "HOLD"

        if "confidence_penalty" in validation:
            if isinstance(decision, dict):
                decision["confidence"] = decision.get("confidence", 1.0) * (1 - validation["confidence_penalty"])
            else:
                decision.confidence *= (1 - validation["confidence_penalty"])
