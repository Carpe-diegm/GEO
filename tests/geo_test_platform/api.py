class TestPlugin:
    name: str = "base_plugin"
    phase: str = "base_phase"
    
    def setup(self):
        pass
        
    def execute(self, event_bus, context):
        raise NotImplementedError("Plugins must implement execute()")
        
    def validate(self, context):
        pass
        
    def teardown(self):
        pass
