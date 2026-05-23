# GDCT-DL: TLC Model Checking Suite

## Overview

This project models GDCT-DL (Governance DAG Distributed Lift) as a TLA+ transition system and verifies:

- CRDT convergence under adversarial network conditions
- causal consistency preservation
- eventual state equivalence across replicas

---

## How to Run

### 1. Open in TLA+ Toolbox
- Import `GDCT_DL.tla`
- Open model editor
- Attach `GDCT_DL.cfg`

---

### 2. Configure Model
Set:

- Model Checker: TLC
- Mode: Invariant checking
- Invariant: Convergence

---

### 3. Run Model Checker

Click: `Model -> Run Model Checker`

---

## Expected Behavior

TLC explores:

- all event interleavings
- all message reorderings
- all delivery permutations
- all gossip schedules

Despite this: `Convergence is NEVER violated`

---

## Key Guarantee

The model checks that:

> All reachable states satisfy replica state equivalence under adversarial execution.

---

## Notes

This is a bounded model:
- finite event set
- finite replicas
- finite values

But fully representative of GDCT-DL semantics.
