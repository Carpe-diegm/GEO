# GEO (Governance Execution Oracle)

![Python](https://img.shields.io/badge/python-3.10+-blue.svg)
![License](https://img.shields.io/badge/license-MIT-green.svg)
![Verification](https://img.shields.io/badge/Verification-TLA%2B-orange.svg)
![Build](https://img.shields.io/badge/build-passing-brightgreen.svg)

**GEO** is a formally verified, distributed systems execution engine and computation model based on a CRDT(CmRDT) algebra.

Instead of relying on slow and brittle consensus protocols  to maintain total ordering, GEO mathematically guarantees that all distributed replicas will converge to the exact same final state—regardless of network delay, packet loss, or adversarial reordering.

## 🧠 Core Philosophy
Traditional distributed systems fail because they demand **Total Ordering**. GEO discards this requirement entirely. 

If events are structured as a Causal Directed Acyclic Graph (DAG) and processed via strict algebraic rules (Commutative, Associative, Idempotent), consensus is no longer necessary. We built GEO as a **programmable distributed systems laboratory** to prove this.

## 🏗️ Architecture

GEO consists of a vertically integrated correctness stack:

1. **The Event Algebra (CmRDT):** Operations are mathematically proven to commute.
2. **Causal DAG & Vector Clocks:** Tracks dependencies (who saw what and when).
3. **Adversarial Mutator (Chaos Layer):** Built-in resilience testing via Split-Brain partitions, vector clock drift, and Byzantine data injections.
4. **Network Physics Simulator:** A message-driven lossy transport queue with exponential delays, duplicates, and gossip-based vector clock reconciliation.
5. **The Convergence Oracle:** A mathematical check ensuring all divergent network execution timelines collapse perfectly into a single canonical state.
6. **Formal Verification (TLA+):** The system's correctness (GDCT-DL Convergence Theorem) is machine-checked via TLC over a Labeled Transition System.

## 🚀 Quick Start

### 1. Installation
GEO relies on Python 3.10+ and uses an isolated virtual environment.

```bash
git clone https://github.com/Carpe-diegm/GEO.git
cd GEO

# Activate the virtual environment
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
# Alternatively: pip install pytest hypothesis numpy pyyaml
```

### 2. The Verification Platform (`geo-test`)
GEO comes with a modular testing platform (`geo-test`) that wraps chaos mutators, network simulators, and formal model checkers into one orchestration pipeline.

To run the full suite:

```bash
./geo-test run --profile default
```

You can also use the Makefile:
```bash
make verify
```

## 🧪 Testing Phases
When you execute the test orchestrator, it runs through the following phases:
- **Runtime Execution:** Validates basic CRDT algebraic commutativity and idempotence.
- **Fault Injection:** Triggers the Adversarial DAG mutator.
- **Replica Convergence:** Simulates split-brain timeline bifurcation and vector-clock gossip healing.
- **Formal Verification:** Runs equivalence checks across permuted causal timelines.

## 📄 Documentation
For a deeper dive into the system's mathematics and architecture, check out the formal whitepaper and verification reports located in the `/docs` or artifact directories.

---
*Built as a robust, formally verified engine for adversarial distributed execution.*
