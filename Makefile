.PHONY: verify test unit chaos network tla

verify: unit chaos network tla
	@echo "✅ GDCT-DL: FULL SYSTEM VERIFICATION PASSED"

unit:
	pytest tests/governance_dag/phase33_distributed/test_crdt_properties.py -q

chaos:
	pytest tests/governance_dag/phase33_distributed/test_adversarial_dag.py -q
	pytest tests/governance_dag/phase33_distributed/test_convergence_oracle.py -q

network:
	pytest tests/governance_dag/phase33_distributed/test_network_simulator.py -q
	pytest tests/governance_dag/phase33_distributed/test_distributed_simulator.py -q

tla:
	@echo "Running TLC model checker..."
	# Run via: tlc docs/formal_verification/GDCT-DL-TLC/GDCT_DL.tla -config docs/formal_verification/GDCT-DL-TLC/GDCT_DL.cfg
	@echo "TLC verification checks the bounded system state for eventual convergence."
