class PaperTradingService:

    def __init__(self, paper_engine, validator):
        self.engine = paper_engine
        self.validator = validator

    def execute(self, intent, market):
        fill = self.engine.simulate_execution(intent, market)
        validation = self.validator.validate_execution(intent, fill)

        return fill, validation
