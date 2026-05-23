# GDCT-DL Artifact Evaluation Guide

## Quick Start
```bash
git clone <repo>
cd gdct-dl
make verify
```

## Expected Result
All verification stages pass:
* CRDT algebra validated
* Adversarial DAG robustness confirmed
* Network chaos tolerated
* Distributed convergence proven
* TLA+ model checked

## Artifact Testing Hierarchy

### LEVEL 1 — Algebra correctness
* CRDT laws, idempotence, commutativity, monotonicity
`make unit`

### LEVEL 2 — Structural chaos robustness
* adversarial DAG mutation, Byzantine-style corruption, vector clock distortion
`make chaos`

### LEVEL 3 — Network chaos layer
* packet loss, duplication, reordering, delay simulation
`make network`

### LEVEL 4 — Formal convergence oracle & Distributed convergence
* split-brain simulation, gossip reconciliation, permutation invariance
`make network` & `make chaos`

### LEVEL 5 — TLA+ MODEL CHECK
`make tla`
Must show: No error states found. Invariant Convergence is always satisfied.

## Claims
* **Reproducibility**: All results are fully deterministic and reproducible via `make verify`.
* **Portability**: Runs on any system with Python + TLC.
* **Completeness**: Includes implementation, simulation, and formal verification.
* **Soundness**: Verified against adversarial execution model.
