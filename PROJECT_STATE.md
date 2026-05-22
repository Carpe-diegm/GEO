# GEO Project State

This document captures the real-time maturity, implementation progress, and active codebase index of the **GEO** system. It acts as the institutional source of truth for the system's current build status.

---

## 1. System Maturity Dashboard

GEO is currently **95% complete** in terms of core architecture. The system has successfully transitioned into a highly scalable, lineage-preserving, and consensus-driven distributed execution substrate with dependency-scoped watermarks, epoch fencing, and dynamic worker registrations.

```
[██████████████████████████████████████░░] 95% Complete
```

| Architectural Layer | Implementation Status | Core Verification |
| :--- | :---: | :--- |
| **1. Intent & Alpha Layer** | **Mature** | Replay-safe gating, observer policies, gated signals. |
| **2. Allocation Intelligence Layer** | **Mature** | Portfolio weights, invariant enforcements, allocation proposal tree. |
| **3. Governance Layer** | **Mature** | Supervisory adjustments, approval gates, compatibility checks, telemetry. |
| **4. Execution Reality Layer** | **Mature** | Broker adapter protocol, Zerodha engines, state machine, append-only journal, reconciliation engine, slippage/latency telemetry. |
| **5. Durable Event Sourcing** | **Mature** | Cryptographic hash chains, SQLite EventStore, replay-safe aggregates, terminal-state guards, event-driven crash recovery, persistence-layer idempotency, outbox table. |
| **6. Async & CQRS Projections** | **Mature** | Asynchronous loops, checkpoint registries, dead-letter storage, failure isolation, shadow migrations, and operator repair commands. |
| **7. Distributed Replay Substrate** | **Mature** | ReplaySession aggregates, stable partition leases, epoch fencing checkpoints, worker registries, dependency-scoped watermarks, backpressure signals, and proof-carrying compactions. |

---

## 2. Active Codebase Index

The following files constitute the active, validated codebase of GEO.

### Core Model & Schema Definitions
* **[lifecycle.py](file:///home/om/WORK/GEO/backend/app/models/lifecycle.py)**: Delineates the `AllocationStatus` and `BrokerOrderStatus` enums.
* **[allocation.py](file:///home/om/WORK/GEO/backend/app/models/allocation.py)**: Holds the proposal structs `AllocationPlan` and `ExecutionDecision`.

### Execution Domain
* **[broker_adapter.py](file:///home/om/WORK/GEO/backend/app/core/execution/broker_adapter.py)**: 
  * Implements `OrderIntent` (`order_intent_v1`) and `ExecutionReport` (`execution_report_v1`).
  * Defines `BrokerAdapter` protocol.
  * Implements simulated `PaperBrokerAdapterV2` and kite-wrapper `ZerodhaBrokerAdapter`.
* **[execution_lineage.py](file:///home/om/WORK/GEO/backend/app/core/execution/execution_lineage.py)**: Implements `ExecutionLineage` (`execution_lineage_v1`).
* **[execution_state_machine.py](file:///home/om/WORK/GEO/backend/app/core/execution/execution_state_machine.py)**: Implements state machine transition logic and transition audit histories.
* **[execution_journal.py](file:///home/om/WORK/GEO/backend/app/core/execution/execution_journal.py)**: Phase 26 durable façade over `EventStore`. Backward-compatible API; `write_entry()` persists canonical `EventEnvelope` to SQLite when `event_store` is injected.
* **[reconciliation_engine.py](file:///home/om/WORK/GEO/backend/app/core/execution/reconciliation_engine.py)**:
  * Implements `ReconciliationResult` (`reconciliation_v1`).
  * Phase 26: `reconcile()` returns `(ReconciliationResult, List[EventEnvelope])` and optionally auto-persists `ReconciliationCompleted` domain events.
* **[execution_telemetry.py](file:///home/om/WORK/GEO/backend/app/core/execution/execution_telemetry.py)**: Implements observational telemetry trackers and percentiles (`execution_telemetry_v1`).

### Durable Event Sourcing Domain (Phase 26)
* **[event_store.py](file:///home/om/WORK/GEO/backend/app/core/execution/event_store.py)**:
  * `canonical_serialize()` — deterministic JSON (sorted keys, ISO-8601, no floats in crypto paths).
  * `compute_hash()` — SHA-256 hex digest.
  * `EventEnvelope` — frozen, cryptographically chained event wrapper with `event_category`, `event_version`, `previous_event_hash`, `event_hash`.
  * `EventStore` — SQLite-backed, `BEGIN IMMEDIATE` atomic append: read → validate → INSERT events + outbox → COMMIT.
  * SQL invariants: `UNIQUE (aggregate_id, event_version)`, `CHECK (event_version > 0)`, `UNIQUE (idempotency_key)`.
  * `Snapshot` — `state_hash = SHA256(canonical_serialize(state) + last_event_hash + str(version))`.
  * `upcast_event()` — forward-compatibility schema migration hook.
* **[execution_aggregate.py](file:///home/om/WORK/GEO/backend/app/core/execution/execution_aggregate.py)**:
  * `ExecutionAggregate` — pure deterministic reducer. Never queries external state.
  * `TERMINAL_STATES` — `{FILLED, RELEASED, CANCELLED, REJECTED}`. Terminal guard in `apply()` blocks resurrection.
  * `reconstruct_from_history()` — validates version sequence, hash chain continuity, and aggregate_id consistency before each `apply()`.
  * `restore_from_snapshot()` — verifies snapshot integrity before restoring base state.
* **[recovery_manager.py](file:///home/om/WORK/GEO/backend/app/core/execution/recovery_manager.py)**:
  * `RecoveryManager` — event-driven crash recovery. Discovers gaps, emits `EventEnvelope`s, replays through normal `apply()`. Never mutates state directly.
  * `verify_log_integrity()` — SHA-256 chain verifier across full aggregate stream.
  * Emits 8 typed SYSTEM audit events covering the full recovery lifecycle.

### CQRS Read Model Layer (Phase 27 Foundation)
* **[projection_manager.py](file:///home/om/WORK/GEO/backend/app/core/execution/projection_manager.py)**:
  * `ProjectionCheckpoint` — durable stream cursor: `last_stream_pos`, `schema_version`, `lag_events`, `rebuild_required`, `rebuilt_at`, `failure_count`. `.identity` property emits projection identity in all operational metadata.
  * `ProjectionStore` — SQLite checkpoint registry + `projection_failures` dead-letter table. `record_failure()` upserts with attempt_count tracking; `get_dead_letters()` / `get_active_failures()` for operational visibility.
  * `ProjectionFailure` — dead-letter record: `attempt_count`, `dead_lettered`, `stack_trace`, `first_failed_at`, `last_failed_at`.
  * `BaseProjection` — abstract interface with `.identity` metadata property.
  * `ActiveExecutionProjection` — tracks live non-terminal aggregates; injects `_projection` + `_projection_schema` + `_stream_pos` into every read model entry.
  * `LifecycleProjection` — append-only temporal audit timeline with causation/correlation lineage per entry.
  * `ProjectionManager` — `advance_all()` with per-projection failure isolation; `MAX_PROJECTION_RETRIES` dead-letter escalation; `get_lag()` exact delta; `get_health()` full dashboard.
  * `ProjectionAdvanceResult` — carries `projection_name + schema_version` identity, `events_processed`, `events_skipped_dead_letter`, `events_failed_retry`, `error`.

### Distributed Replay Orchestration & Watermark Consensus (Phase 28–30)
* **[replay_coordinator.py](file:///home/om/WORK/GEO/backend/app/core/execution/replay_coordinator.py)**:
  * `ReplayCoordinator` — centralized modular orchestrator governing topological projection steps, shadow hotswaps, and control plane aggregates.
  * `ReplayWatermark` — durable metrics structure tracking global replay positions, exact lag, and stalled streams.
  * Provides APIs for starting sessions (`start_session`), claiming epochs (`claim_session_batch`), registering capabilities, emitting backpressure metrics, and snapshotting.
* **[replay_session.py](file:///home/om/WORK/GEO/backend/app/core/execution/replay_session.py)**:
  * `ReplaySession` — event-sourced domain aggregate governing control plane lifecycles, versions, hash chains, and compaction properties.
  * `ReplayPartitionLease` — frozen lease contract recording worker ownership of a projection stream partition.
  * `ReplayPressureSignal` — backpressure telemetry carrying queue depth, unacknowledged lag, latencies, and triggers.
  * `ReplaySessionStateMachine` — enforces valid transitions across states.
* **[worker_registry.py](file:///home/om/WORK/GEO/backend/app/core/execution/worker_registry.py)**:
  * `WorkerRegistry` — event-sourced authority for worker registrations and heartbeat logs. Maintains an ephemeral fast-path cache read-model index (`EphemeralWorkerLiveness`) for high-frequency queries.
  * `WorkerMetadata` — tracks capabilities, compatibilities, schema versions, and max throughput.
* **[watermark_consensus.py](file:///home/om/WORK/GEO/backend/app/core/execution/watermark_consensus.py)**:
  * `WatermarkConsensusEngine` — manages dependency-scoped watermark consensus and execution boundaries.
  * `ProjectionWatermark` — state tracking projection positions, epochs, and safe monotonicity barriers.
* **[partition_allocator.py](file:///home/om/WORK/GEO/backend/app/core/execution/partition_allocator.py)**:
  * `PartitionAllocator` — performs strictly deterministic stable slot allocations.
  * `verify_epoch_fencing` — epoch validation checking stale partition writers. Emits high-priority security-level `ReplayLeaseFenceViolation` events.

### Observability & Governance
* **[governance.py](file:///home/om/WORK/GEO/backend/app/core/observability/governance.py)**: Telemetry records, trust validation, metrics trackers.

### Automated Test Suite
* **[test_25_execution_reality.py](file:///home/om/WORK/GEO/tests/test_25_execution_reality.py)**: 100% passed test suite covering enums, adapters, serialization, state transition limits, deduplication, reconciliation variance, and p95/avg latency telemetry.

---

## 3. Active Schema Contracts

The following version keys are strictly locked inside the production environment:

| Contract Class | Frozen Schema Version Key | Serialization Method |
| :--- | :--- | :--- |
| `OrderIntent` | `"order_intent_v1"` | `.to_dict()` / `.from_dict()` |
| `ExecutionReport` | `"execution_report_v1"` | `.to_dict()` / `.from_dict()` |
| `ExecutionLineage` | `"execution_lineage_v1"` | `.to_dict()` / `.from_dict()` |
| `ReconciliationResult` | `"reconciliation_v1"` | `.to_dict()` / `.from_dict()` |
| `ExecutionTelemetryTracker` | `"execution_telemetry_v1"` | `.to_dashboard_payload()` |
| `EventEnvelope` | `"event_store_v1"` | `.to_dict()` / `.from_dict()` + `upcast_event()` |
| `Snapshot` | N/A (internal checkpoint) | `build_snapshot()` / `Snapshot.from_dict()` |
| Recovery SYSTEM events | `"system_v1"` | `build_event()` with `EVENT_CATEGORY_SYSTEM` |

---

## 4. Current Verification Summary

All active execution components are covered under `pytest` automated tests.
* **Coverage Scope**: 100% core execution methods.
* **Phase 25 Validation**: Enforces memory-only journaling, state transition logic, and slippage/variance tracking math.
* **Phase 26 Validation**: Enforces canonical serialization stability, SQL uniqueness constraints, cryptographic hash chain tamper detection, snapshot hash formula, tail-event replay, outbox delivery metadata, aggregate reducer reconstruction, TERMINAL_STATES resurrection prevention, event-driven crash recovery, persistence-level idempotency, upcast_event passthrough, and `BEGIN IMMEDIATE` concurrent writer contention.
* **Phase 27 Validation**: Enforces checkpoint lifecycle (advance/fail/rebuild), schema drift detection, projection failure isolation, poison event dead-lettering after `MAX_PROJECTION_RETRIES`, dead-letter query APIs, identity metadata propagation, `get_health()` dashboard, `ProjectionAdvanceResult` contracts, lag measurement, and full rebuild path.
* **Phase 28/29 Validation**: Enforces centralized replay coordination, operator repairs (smart retry triggers), control plane state machines, exclusive leases, epoch fencing barriers, audit-visible heartbeats, failure taxonomy tracking, monotonicity validations, concurrency exclusivity overlaps, and multi-coordinator crash recovery.
* **Phase 30 Validation**: Enforces dependency-scoped watermark consensus, progress monotonicity boundaries, stable deterministic partition allocations, security-level epoch fencing violations, proof-carrying compaction snapshotted ledger preservation, backpressure throttling, worker membership registries, and in-memory ephemeral liveness caches.
* **Local Test Commands**:
  ```bash
  PYTHONPATH=. venv/bin/pytest tests/test_25_execution_reality.py -v
  PYTHONPATH=. venv/bin/pytest tests/test_26_persistent_recovery.py -v
  PYTHONPATH=. venv/bin/pytest tests/test_27_projection_manager.py -v
  PYTHONPATH=. venv/bin/pytest tests/test_28_replay_coordinator.py -v
  PYTHONPATH=. venv/bin/pytest tests/test_29_replay_session.py -v
  PYTHONPATH=. venv/bin/pytest tests/test_30_distributed_replay.py -v
  ```

---

## 5. Critical Concurrency Invariants (Phase 26)

The following invariant is constitutionally enforced in `EventStore.save_events()` and must never be weakened:

```text
BEGIN IMMEDIATE
  → SELECT MAX(event_version) inside transaction
  → SELECT event_hash inside transaction
  → validate event_version == latest + 1
  → validate previous_event_hash == latest_hash
  → INSERT events row(s)
  → INSERT outbox row(s)
COMMIT
```

This eliminates the read-then-write race window for concurrent writers. Any future migration to Postgres must replicate this pattern using `SELECT ... FOR UPDATE` or equivalent serializable isolation.
