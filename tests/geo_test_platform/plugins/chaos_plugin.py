import subprocess
from tests.geo_test_platform.api import TestPlugin

class ChaosPlugin(TestPlugin):
    name = "chaos"
    phase = "chaos_testing"
    
    def execute(self, event_bus, context):
        event_bus.emit(self.name, self.phase, "execute_pytest", "info", {"target": "test_adversarial_dag.py"})
        
        result = subprocess.run(
            ["pytest", "tests/governance_dag/phase33_distributed/test_adversarial_dag.py", "-q"],
            capture_output=True, text=True
        )
        
        if result.returncode != 0:
            event_bus.emit(self.name, self.phase, "pytest_failed", "error", {"output": result.stdout})
            raise RuntimeError("Adversarial DAG test failed")
        else:
            event_bus.emit(self.name, self.phase, "pytest_passed", "info", {"output": "Chaos tests passed"})
