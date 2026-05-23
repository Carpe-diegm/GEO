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
| `occurred_at` (EventEnvelope) | `datetime.now(timezone.utc).isoformat()` | **ISO-8601 UTC string only. Never a float. Used in cryptographic hash content.** |

* **Rule 6.1 (No Floats in Crypto Paths)**: `occurred_at` inside `EventEnvelope` and all fields that participate in `compute_hash()` inputs MUST be ISO-8601 UTC strings. Float timestamps are prohibited in any field that feeds a SHA-256 computation.

---

## 7. Event Store Atomicity Law (Phase 26)

The following sequence is the **constitutionally mandated write path** for the `EventStore`. It must execute inside a single `BEGIN IMMEDIATE` transaction. No step may be reordered or moved outside the transaction boundary.

```text
BEGIN IMMEDIATE
  → SELECT MAX(event_version)          [inside transaction]
  → SELECT latest event_hash           [inside transaction]
  → assert event.event_version == latest_version + 1
  → assert event.previous_event_hash == latest_hash
  → INSERT INTO events (...)
  → INSERT INTO event_outbox (...)
COMMIT
```

* **Rule 7.1 (Atomicity Invariant)**: All of the above steps are a single atomic unit. Any failure rolls back the entire batch. Partial writes must never reach the store.
* **Rule 7.2 (Postgres Migration Rule)**: When migrating to Postgres, the `BEGIN IMMEDIATE` pattern must be replaced with `SELECT ... FOR UPDATE` or `SERIALIZABLE` isolation level. The logical invariant must be preserved exactly.
* **Rule 7.3 (Hash Chain Enforced at Write)**: `previous_event_hash` is validated at write time, not only at read/replay time. A hash chain break is a hard rejection, not a warning.

---

## 8. Event Immutability Law (Phase 26)

Events persisted in the `events` table are **permanently immutable**.

* **Rule 8.1 (No Row Mutations)**: `UPDATE` statements on the `events` table are unconstitutional. Only `SELECT` and `INSERT` are permitted.
* **Rule 8.2 (Compensating Events)**: Corrections are expressed as new compensating `DOMAIN` events with the next sequential `event_version`. They are appended, never overwrites.
* **Rule 8.3 (Tamper Detectability)**: Any modification to a persisted event's payload, hash fields, or version must be detectable by `RecoveryManager.verify_log_integrity()`. The test suite must include at least one tamper-detection assertion per release cycle.

---

## 9. Recovery Replay Law (Phase 26)

Crash recovery must never bypass the normal `ExecutionAggregate.apply()` pipeline.

* **Rule 9.1 (Recovery-is-Replay)**: All broker-discovered gaps must be expressed as standard `EventEnvelope` objects and persisted to the `events` table before being applied. `apply()` is the sole state mutation entrypoint.
* **Rule 9.2 (Terminal Resurrection Prohibition)**: `TERMINAL_STATES = {FILLED, RELEASED, CANCELLED, REJECTED}`. Any `DOMAIN` or `INTEGRATION` event applied to a terminal aggregate raises `TerminalStateViolationError`. Recovery loops must check terminal state before emitting gap events.
* **Rule 9.3 (SYSTEM Events on Terminal Aggregates)**: `EVENT_CATEGORY_SYSTEM` audit events (recovery audit trail) are permitted on terminal aggregates. They increment `event_version` but do not mutate domain state.
* **Rule 9.4 (Snapshot Non-Authority)**: Snapshots are replay-acceleration checkpoints only. They are never the authoritative state. Replay = snapshot base + tail events through `apply()`.

---

## 10. Projection Failure & Repair Law (Phase 27)

Projections are derived read models over the immutable event stream. They must remain structurally decoupled from both write-path execution and other projections.

* **Rule 10.1 (Failure Isolation)**: An exception thrown during event application in one projection must never abort or stall the advancement of other projections, nor may it block writes to the authoritative event stream.
* **Rule 10.2 (Poison Event Dead-Lettering)**: If a projection fails to process an event `MAX_PROJECTION_RETRIES` times, the event must be marked as dead-lettered, logged, and skipped. The projection cursor must advance past the poison event to prevent global lag.
* **Rule 10.3 (No Direct read-model mutations)**: Read models are pure projections of the event stream. They must never be manually updated or patched directly. Any correction or adjustment to a read model must be done by repairing the projection logic and triggering a rebuild from scratch, or by appending compensating events to the main stream.
* **Rule 10.4 (Traceable Repair Commands)**: Four explicit, audit-logged repair actions are authorized at the projection management boundary:
  * `skip_event(projection_name, event_id)`: Force skips a stuck event immediately by dead-lettering it.
  * `retry_dead_letter(projection_name, event_id)`: Resets attempt count and rewinds the projection cursor to reprocess a previously failed event.
  * `rebuild_from_scratch(projection_name)`: Triggers a full purge and re-applies the event stream from position 0.
  * `patch_checkpoint(projection_name, stream_position)`: Manually shifts the progress cursor to skip or reprocess historical stream slices.

---

## 11. Replay Coordination Law (Phase 28)

To support complex CQRS schema migrations, high-throughput rebuilds, and topological projection scheduling, GEO enforces strict replay coordination and migration protocols.

* **Rule 11.1 (Causal Lineage for Repairs)**: Every operator repair action must emit an immutable `EVENT_CATEGORY_SYSTEM` event back to the `EventStore`. These events must carry explicit causal parameters (`causation_id`, `correlation_id`, `target_event_id`, `target_stream_position`), forming a navigable causal graph.
* **Rule 11.2 (Double-Buffered Hot Swaps)**: During schema migrations or projection rebuilds, active read models must never be mutated or cleared in place. The system must instantiate a `shadow` version of the new projection, catch up historical events in background batches, and atomically swap the active query registry pointer once catch-up lag reaches zero. Only then may the old version be retired.
* **Rule 11.3 (Topological Dependency Ordering)**: If projections depend on the outputs of other projections, they must be advanced in topological sequence. The coordinator must validate the dependency graph before execution and reject any cyclic graphs by raising a `ProjectionDependencyCycleError`.
* **Rule 11.4 (Deterministic Throttling Boundaries)**: Catch-up throttling must operate on fixed `stream_position` batch windows rather than elapsed time durations. The progress checkpoint must be committed to the database at the exact window boundary before any throttle sleep is applied, guaranteeing deterministic recovery and restart resumability.
* **Rule 11.5 (Immutable Projection Version Identity)**: Projections must be uniquely and globally identified by the triple `(projection_name, schema_version, instance_id)`. Multiple shadow versions of the same projection name must be allowed to coexist, rebuild, or rollback without resource collision.
* **Rule 11.6 (Coordination Observability)**: The orchestration layer itself must remain replay-visible by emitting `SYSTEM` events to the ledger for all orchestration milestones, including `ReplayBatchStarted`, `ReplayBatchCompleted`, `ProjectionHotSwapStarted`, `ProjectionHotSwapCompleted`, and `ProjectionDependencyCycleDetected`.

---

## 12. Replay Session Governance Law (Phase 29)

This section establishes binding rules for replay sessions running under durable, event-sourced control planes.

* **Rule 12.1 (Replay Session Immutability)**: Replay session state transitions must derive strictly from immutable events persisted in the canonical event store. Mutable database rows or transient process state are prohibited from serving as the primary authority for replay session status.
* **Rule 12.2 (Deterministic Partition Ownership)**: Execution partitions of a replay session must have explicit, exclusive ownership assigned to a designated worker through a time-limited lease contract. Leases must enforce deterministic expiration if the claiming worker's heartbeats cease.
* **Rule 12.3 (Exclusivity Invariant)**: To prevent concurrent write collision, a projection name can only be actively replayed by a single running ReplaySession. If a session is initiated on a projection already locked by an active, unexpired session lease, the system must immediately reject the execution.
* **Rule 12.4 (Replay Monotonicity Law)**: Replay sessions must never regress stream progression or watermark states. Recovered or resumed sessions must continue strictly from the highest durably acknowledged replay boundary.

---

## 13. Watermark Consensus and Parallel Execution Laws (Phase 30)

This section establishes formal distributed consistency invariants for parallel execution pipelines, consensus boundaries, and worker coordination.

* **Rule 13.1 (Watermark Non-Violation)**: Downstream projections must never advance past the safe visiblity boundary established by their dependency DAG. Causal regression or out-of-order reading across dependencies is strictly prohibited.
* **Rule 13.2 (Fencing Epoch Invariant)**: Replay partition checkpoints containing historical epochs must be rejected atomically on the event store. Stale worker writes must trigger security-level governance rejection events.
* **Rule 13.3 (Worker Registry Lineage)**: All worker membership actions, capabilities, and dynamic status updates must be fully event-sourced and recorded in the canonical EventStore as lineage-visible ledger records.
* **Rule 13.4 (Partition Identity Stability)**: Partition ownership transfers must preserve stable, distinct partition identifiers across epoch boundaries and worker reassignments to ensure deterministic rebalancing and retries.
* **Rule 13.5 (Canonical Ledger Preservation)**: Replay compaction may optimize memory and reconstruction paths through proof-carrying snapshots but is strictly prohibited from truncating, deleting, or mutating canonical event log history.
* **Rule 13.6 (Dependency-Scoped Visibility)**: Replay visibility guarantees and execution barriers must be evaluated against dependency-local consensus watermarks, never using coarse cluster-global minima.


---

## 14. Autonomous Governance and Operational Telemetry Laws (Phase 31)

This section establishes rules for operational cognition, guaranteeing that the system's own behavior modeling remains native to the execution domain.

* **Rule 14.1 (Single Canonical Ledger Law)**: Telemetry driving governance decisions must never bypass the primary `EventStore`. Parallel operational event stores are prohibited. Scalability must be achieved via `TelemetryReductionWindow` batched events, operational projections, and archival tiers.
* **Rule 14.2 (Governance Action Traceability Law)**: Governance intervention must be split into two explicit event types: `Governance Intent` (a recommended action or policy evaluation) and `Governance Action` (the execution of the intent). Both must be immutably recorded to the ledger.
* **Rule 14.3 (Autonomous Remediation Determinism Law)**: All operational policies and remediation decisions must evaluate deterministically based on the ledger state.
* **Rule 14.4 (SLO Replayability Law)**: Operational aggregates and Service Level Objectives (e.g., lag budgets, freshness windows) must be exactly reconstructable bit-for-bit from historical reduction windows.
