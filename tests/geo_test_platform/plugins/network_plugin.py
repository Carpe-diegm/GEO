import subprocess
from tests.geo_test_platform.api import TestPlugin

class NetworkPlugin(TestPlugin):
    name = "network"
    phase = "network_simulation"
    
    def execute(self, event_bus, context):
        targets = ["test_network_simulator.py", "test_distributed_simulator.py"]
        
        for target in targets:
            event_bus.emit(self.name, self.phase, "execute_pytest", "info", {"target": target})
            result = subprocess.run(
                ["pytest", f"tests/governance_dag/phase33_distributed/{target}", "-q"],
                capture_output=True, text=True
            )
            
            if result.returncode != 0:
                event_bus.emit(self.name, self.phase, "pytest_failed", "error", {"output": result.stdout, "target": target})
                raise RuntimeError(f"Network simulation failed: {target}")
                
        event_bus.emit(self.name, self.phase, "pytest_passed", "info", {"output": "All network and distributed simulators passed"})
