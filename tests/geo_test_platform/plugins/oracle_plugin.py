import subprocess
from tests.geo_test_platform.api import TestPlugin

class OraclePlugin(TestPlugin):
    name = "oracle"
    phase = "convergence_oracle"
    
    def execute(self, event_bus, context):
        event_bus.emit(self.name, self.phase, "execute_pytest", "info", {"target": "test_convergence_oracle.py"})
        
        result = subprocess.run(
            ["pytest", "tests/governance_dag/phase33_distributed/test_convergence_oracle.py", "-q"],
            capture_output=True, text=True
        )
        
        if result.returncode != 0:
            event_bus.emit(self.name, self.phase, "pytest_failed", "error", {"output": result.stdout})
            raise RuntimeError("Convergence Oracle failed")
        else:
            event_bus.emit(self.name, self.phase, "pytest_passed", "info", {"output": "Convergence Oracle assertions passed"})
