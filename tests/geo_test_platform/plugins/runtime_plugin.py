import subprocess
from tests.geo_test_platform.api import TestPlugin

class RuntimePlugin(TestPlugin):
    name = "runtime"
    phase = "runtime_validation"
    
    def execute(self, event_bus, context):
        event_bus.emit(self.name, self.phase, "execute_pytest", "info", {"target": "test_crdt_properties.py"})
        
        result = subprocess.run(
            ["pytest", "tests/governance_dag/phase33_distributed/test_crdt_properties.py", "-q"],
            capture_output=True, text=True
        )
        
        if result.returncode != 0:
            event_bus.emit(self.name, self.phase, "pytest_failed", "error", {"output": result.stdout})
            raise RuntimeError("CRDT properties validation failed")
        else:
            event_bus.emit(self.name, self.phase, "pytest_passed", "info", {"output": "All CRDT invariants passed"})
