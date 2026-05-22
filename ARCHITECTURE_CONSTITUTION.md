# GEO Architecture Constitution

This constitution establishes the permanent, invariant architectural principles of **GEO** (Governance-aware Execution Orchestration). These rules are legally binding on all future code changes, automated refactorings, and AI-driven system extensions. 

GEO is designed to act as an **institutional-grade, replay-safe, and governance-aware algorithmic execution system**. Any modification that violates the invariants set forth in this document is definitionally invalid.

---

## 1. Core Principles of Domain Isolation

The system consists of five strictly isolated domains. Information and state are allowed to flow *downward* (from Allocator to Execution) or *observational-only* (from Telemetry to Dashboard). **Operational execution reality must never contaminate allocator determinism.**

```mermaid
graph TD
    A["Allocator (Mathematical Intent)"] -->|Proposal| G["Governance (Supervisory Gating)"]
    G -->|Execution Decision| E["Execution Domain (Operational Reality)"]
    E -->|Raw Callbacks| J["Execution Journal (Immutable Ledger)"]
    J -->|Verified Events| R["Reconciliation Engine (Sole State Authority)"]
    R -->|Telemetry| O["Observability Domain (Read-Only)"]
    
    style A fill:#d4edda,stroke:#28a745,stroke-width:2px
    style G fill:#fff3cd,stroke:#ffc107,stroke-width:2px
    style E fill:#f8d7da,stroke:#dc3545,stroke-width:2px
    style J fill:#e2e3e5,stroke:#383d41,stroke-width:2px
    style R fill:#cce5ff,stroke:#004085,stroke-width:2px
    style O fill:#e8dbfc,stroke:#6f42c1,stroke-width:2px
```

### Domain Taxonomy & Rules

| Domain | Scope & Responsibility | State Mutability | Data Contamination Bounds |
| :--- | :--- | :--- | :--- |
| **1. Allocator Domain** | Pure mathematical alpha mapping, risk budgets, and proposal weight generation. | **Read-Only** relative to current execution. | Cannot ingest execution fills, slippage metrics, or current broker statuses. Must remain 100% deterministic and replayable. |
| **2. Governance Domain** | Gating taxonomy, supervisory approval policies, manual/automatic capital adjustments. | Mutates proposals to **Approved Decisions** once. | Consumes Allocator proposals. Independent of the active execution loops or real-time broker states. |
| **3. Execution Domain** | Broker connectivity, order routing, callback receipt, and network state management. | High mutability, transient and asynchronous. | Isolated behind structural protocol interfaces (`BrokerAdapter`). Cannot alter Allocator signals or Governance rules. |
| **4. Reconciliation Domain** | Match operational fills vs governance intent. Sole post-execution state transition authority. | Single-write transition authority. | Consumes execution reports and governance decisions. Authoritative outcome output. |
| **5. Observability Domain** | Telemetry, logging, metrics generation, latency percentiles, slippage reports. | **Write-Only/Read-Only** metrics sink. | Observational-only. Metrics may never feed back into allocator formulas or trigger algorithmic weight alterations. |

---

## 2. Lineage Preservation & Replay Integrity

Deterministic replay is the foundational trust metric of GEO. If a past trading day cannot be reconstructed step-by-step with 100% bit-for-bit decision matching, the system has failed.

### The Canonical Lineage Chain
Every order or event must carry an explicit, immutable lineage graph containing:
```python
allocation_plan_id → execution_request_id → broker_order_id → execution_report_ids[] → reconciliation_id
```
* **Rule 2.1**: No record may exist in the database or logs without a valid, traceable pointer back to its parent `allocation_plan_id`.
* **Rule 2.2**: Multi-broker splits or order retries must append new branches to `execution_report_ids[]` while retaining the original `execution_request_id`. Fills must never be merged or averaged inside the report itself; they must remain discrete events to preserve exact exchange sequencing.

---

## 3. Immutable Execution Journaling (Event Sourcing)

All changes in the operational execution state must be event-sourced.

* **Rule 3.1**: The `ExecutionJournal` is an append-only, logically immutable log. Once written, a `JournalEntry` cannot be modified, deleted, or reordered.
* **Rule 3.2**: No database state change or state-machine transition is permitted to occur before the triggering event is successfully logged to the `ExecutionJournal`.
* **Rule 3.3 (Deduplication Guarantee)**: The journal must proactively reject:
  * Any order submission containing a duplicate `idempotency_key`.
  * Any callback or report containing a duplicate `exchange_execution_id`.

---

## 4. State Machine & Capital Release Invariants

The `ExecutionStateMachine` acts as the structural gateway for the system's capital life cycle.

```mermaid
stateDiagram-v2
    [*] --> RESERVED
    RESERVED --> APPROVED
    RESERVED --> RELEASED : Governance Reject / Timeout
    APPROVED --> EXECUTING
    APPROVED --> CANCELLED : Manual Override
    APPROVED --> RELEASED : Timeout
    EXECUTING --> ACKNOWLEDGED
    EXECUTING --> REJECTED : Broker Rejection
    EXECUTING --> CANCELLED : Network Cancel
    ACKNOWLEDGED --> PARTIALLY_FILLED
    ACKNOWLEDGED --> FILLED : Full Fill
    ACKNOWLEDGED --> CANCELLED : Order Cancelled
    ACKNOWLEDGED --> REJECTED : Order Rejected
    PARTIALLY_FILLED --> PARTIALLY_FILLED : Cumulative Fills
    PARTIALLY_FILLED --> FILLED : Full Fill
    PARTIALLY_FILLED --> CANCELLED : Remaining Canceled
    FILLED --> [*] : Terminal (No Automatic Release)
    CANCELLED --> RELEASED
    REJECTED --> RELEASED
    RELEASED --> [*] : Capital Returned to Buffer
```

### Invariants:
* **Rule 4.1 (`FILLED` is Terminal)**: Once the state machine reaches `FILLED`, the state transition is strictly terminated. Fills represent realized portfolio exposure. Under no circumstances may a `FILLED` transition to `RELEASED` occur automatically. Capital in `FILLED` states can only be un-allocated via an explicit sell, unwind, or portfolio-rebalancing flow.
* **Rule 4.2 (Failed State Release)**: Only failed execution paths (`CANCELLED` or `REJECTED`) are permitted to transition into `RELEASED`, which triggers the automatic return of the locked capital back to the cash reservation buffer.

---

## 5. Frozen Institutional Schemas

All core operational contracts are versioned, frozen dataclasses. Modifications require a formal migration workflow, major version increment, and backward-compatible replay adapters.

### Frozen Schema Inventory

```python
ORDER_INTENT_SCHEMA_VERSION = "order_intent_v1"
EXECUTION_REPORT_SCHEMA_VERSION = "execution_report_v1"
EXECUTION_LINEAGE_SCHEMA_VERSION = "execution_lineage_v1"
RECONCILIATION_SCHEMA_VERSION = "reconciliation_v1"
EXECUTION_TELEMETRY_SCHEMA_VERSION = "execution_telemetry_v1"
```

* **Rule 5.1 (No Silent Field Injections)**: No fields may be added to or deleted from frozen execution schemas without updating the minor schema version and registering a serialization mapping inside the schema registry.
* **Rule 5.2 (Serialized Verification)**: All contracts must implement standard `.to_dict()` and `.from_dict()` serialization. In-memory pointers must never be stored inside event payloads; only fully serialized primitive types are allowed to preserve replayable state reconstruction.

---

## 6. Time and Clock Authorities

Time discrepancies are the primary cause of replay drift. GEO enforces a rigid clock authority policy:

| Timestamp Attribute | Authority Source | Purpose |
| :--- | :--- | :--- |
| `created_at` | GEO Local Clock (POSIX `time.time()`) | Absolute epoch creation time for local records. |
| `exchange_timestamp` | Exchange Matcher Clock (Epoch float) | Authoritative sequencing key for high-frequency events. |
| `reported_at` | GEO Callback Receiver Clock | Measure external API latency. |
| `reconciled_at` | Reconciliation Engine Engine | Authoritative timestamp for state lifecycle transitions. |
