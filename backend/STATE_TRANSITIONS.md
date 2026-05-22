# Allocation Lifecycle State Transitions

This document formally defines the deterministic execution-state orchestration within GEO. It guarantees replay realism, state safety, and correct capital accounting across the allocation lifecycle.

## 1. Allocation States

| State | Semantic Meaning |
| :--- | :--- |
| **RESERVED** | Provisional capital lock acquired by the Allocator Core. |
| **APPROVED** | Governance acceptance by the Supervisor (Operator or System). |
| **EXECUTING** | Hand-off to broker/execution engine. |
| **PARTIALLY_FILLED**| Broker executed partial quantity; awaiting remainder. |
| **FILLED** | Finalized execution. |
| **RELEASED** | Capital returned to the available cash buffer (from rejection, timeout, or reduction). |

## 2. Allowed Transitions & Legality

Illegal transitions MUST fail deterministically, log governance telemetry, and NEVER silently mutate state.

| Current State | Allowed Next States | Trigger Event |
| :--- | :--- | :--- |
| **None** | `RESERVED` | Allocator generates `AllocationPlan`. |
| **RESERVED** | `APPROVED`, `RELEASED` | Supervisor queue resolution, Human Approval, or Timeout. |
| **APPROVED** | `EXECUTING`, `RELEASED` | Router begins live/paper execution, or pre-trade validation fails. |
| **EXECUTING** | `PARTIALLY_FILLED`, `FILLED`, `RELEASED` | Broker callbacks/updates. `RELEASED` if rejected by exchange. |
| **PARTIALLY_FILLED**| `FILLED`, `RELEASED` | Broker finalizes remainder, or cancels remainder (`RELEASED` of pending). |
| **FILLED** | *Terminal* | Execution completes successfully. |
| **RELEASED** | *Terminal* | Capital is returned. |

### Forbidden Transition Examples

The following are representative forbidden transitions, not an exhaustive list:

| From | To | Reason |
| :--- | :--- | :--- |
| `FILLED` | `RESERVED` | Terminal realized exposure cannot become provisional again. |
| `FILLED` | `RELEASED` | Filled exposure requires explicit sell/rebalance logic, not allocation cleanup. |
| `RELEASED` | `APPROVED` | Released capital must be reserved through a new allocation plan. |
| `RESERVED` | `EXECUTING` | Governance approval cannot be skipped. |
| `APPROVED` | `FILLED` | Broker execution state cannot be skipped. |
| `PARTIALLY_FILLED` | `APPROVED` | Execution progress cannot move backward into governance state. |

Rejected transitions MUST leave both lifecycle state and portfolio accounting unchanged.

## 3. Exposure Mutation Timing

Portfolio exposure mutation is strictly coupled to specific lifecycle transitions to prevent replay ambiguity.

| State | Exposure Effect |
| :--- | :--- |
| **RESERVED** | `pending_allocations` INCREASES. No change to realized. |
| **APPROVED** | No exposure change. (Approval is purely governance state). |
| **EXECUTING** | No exposure change. |
| **PARTIALLY_FILLED**| `pending_allocations` DECREASES (by filled amount); `sector_exposures` INCREASES (by filled amount). |
| **FILLED** | `pending_allocations` DECREASES (by remaining filled); `sector_exposures` INCREASES (by remaining filled). |
| **RELEASED** | `pending_allocations` DECREASES (by released amount); `available_cash` INCREASES (by released amount). |

`APPROVED` is explicitly governance-only. It MUST NOT change pending exposure, sector exposure, available cash, or total realized exposure.

If the Supervisor approves a smaller amount, reservation reduction must happen while the allocation is still `RESERVED`, before the `APPROVED` transition. If the Supervisor approves zero, the allocation transitions from `RESERVED` to `RELEASED`.

`PARTIALLY_FILLED` uses cumulative filled amount semantics. Each broker update converts only the incremental delta from pending exposure into realized sector exposure.

## 4. Reservation Semantics & Cleanup

Orphaned reservations lead to deadlocked exposure and replay divergence. 
- **Reservation Expiration**: All `RESERVED` allocations are subject to a strict `reservation_timeout_ms`.
- **Deterministic Cleanup**: The system MUST automatically sweep and transition timed-out reservations to `RELEASED`, guaranteeing that pending capital is deterministically returned.
- **Terminal Cleanup**: `RELEASED` returns only unfilled pending capital. Any already filled portion remains realized exposure and must be unwound by a separate execution lifecycle.

## 5. Invariant Enforcement Points

- **Pre-Reservation (Allocator)**: `pending + realized <= sector_cap` and `total_exposure <= max_total_exposure`.
- **Post-Reservation (Supervisor)**: Adjustments can only REDUCE reserved weight while the allocation is still `RESERVED`, never during `APPROVED`.
- **Execution Updates**: `PARTIALLY_FILLED` and `FILLED` convert pending exposure into realized exposure exactly once.
- **Resolution (Execution)**: The transition to `FILLED` or `RELEASED` must never result in negative pending allocations.
- **Transition Guard**: Illegal transitions are rejected before state mutation.

## 6. Replay Guarantees

By decoupling the mathematical reservation (`RESERVED`) from the execution decision (`APPROVED`), the platform ensures:
`Same Portfolio Snapshot + Same Intents + Same Policy = Identical AllocationPlan (RESERVED)`.
Human or systemic latency during the `APPROVED` or `EXECUTING` phases does not back-propagate into the core Allocator math.

Every replayable allocation event must preserve:
- `allocation_plan_id`
- `from_state`
- `to_state`
- `reserved_amount_usd`
- `filled_amount_usd`
- `pending_amount_usd`
- `sector`
- `timestamp`
- rejection reason for illegal transitions, if any
