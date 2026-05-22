# Normalized Sector Signal Spec

This document defines the replay contract for sector expansion signals produced by `SectorObserverManager`.

## 1. Purpose

Sector observers may use sector-local heuristics, but the allocator consumes one normalized signal shape.

This preserves:
- deterministic replay
- cross-sector policy comparison
- auditability of gating decisions
- future sector onboarding without router branching

## 2. Signal Shape

| Field | Meaning |
| :--- | :--- |
| `sector` | Canonical sector identity, such as `TELECOM` or `IT`. |
| `eligible` | Final deterministic eligibility after observer output and sector policy gates. |
| `alpha_bps` | Normalized expansion alpha in basis points. Positive means the candidate is expected to improve slippage versus the portfolio baseline. |
| `meta` | Raw observer output preserved for compatibility and forensic audit. |
| `observer_name` | Class/name of the observer that generated the raw signal. |
| `observer_version` | Observer semantic version, or `unknown` until the observer declares one. |
| `source_metrics` | Metrics supplied to the observer and policy layer, such as slippage baseline, regime, phase, and window state. |
| `normalization_version` | Version of this normalized signal contract. |
| `gating_taxonomy_version` | Version of the gating reason taxonomy used to classify eligibility. |
| `gating_reason` | Deterministic reason for final eligibility or rejection. |
| `policy_name` | Name of the sector policy that applied final gates. |
| `policy_version` | Version of the sector policy. |

## 3. Eligibility Semantics

Eligibility is produced in two steps:

| Step | Owner | Rule |
| :--- | :--- | :--- |
| Observer signal | `SectorObserver` | Computes sector-local opportunity and raw alpha. |
| Policy gate | `SectorPolicy` | Applies deterministic gates such as regime, market phase, and sector window. |

Router code must consume `eligible` and `alpha_bps`; it must not duplicate sector-specific gating logic.

## 4. Gating Reasons

`gating_reason` values must come from the stable taxonomy in `GATING_REASON_SPEC.md`.

Current normalized signal reasons:

| Reason | Meaning |
| :--- | :--- |
| `ELIGIBLE` | Observer indicated opportunity and all policy gates passed. |
| `OBSERVER_NOT_ELIGIBLE` | Sector observer did not identify an expansion opportunity. |
| `REGIME_BLOCKED_STRESSED` | Smoothed regime is `STRESSED`. |
| `SESSION_CLOSED_TELECOM_WINDOW` | Telecom expansion window is closed. |
| `SESSION_CLOSED_MARKET_PHASE` | Current market phase is incompatible with expansion. |
| `UNKNOWN` | Signal was not normalized through the manager. This should not appear in production manager output. |
| `UNCLASSIFIED` | Legacy or external value could not be mapped into the taxonomy. |
| `INTERNAL_ERROR` | Policy evaluation failed due to an internal system error. |

## 5. Replay Guarantee

Given the same:
- raw observer output
- sector metadata
- sector policy
- source metrics
- normalization version
- gating taxonomy version

the same normalized sector signal must be produced.

This makes normalized signal semantics part of GEO's replay contract.

## 6. Replay Compatibility Validation

Replay analysis should validate normalized signals before comparison or aggregation.

The compatibility preflight checks:
- `normalization_version`
- `gating_taxonomy_version`
- known `gating_reason`
- deprecated reason usage
- optional stored category consistency

Signals that fail compatibility should not be silently included in cross-policy analytics.

Compatibility severities:

| Severity | Meaning |
| :--- | :--- |
| `INFO` | Cosmetic or informational drift; analytics may proceed. |
| `WARNING` | Replay is still analyzable, but interpretation should be reviewed. |
| `ERROR` | Analytics are unsafe; signal should be excluded or migrated. |
| `FATAL` | Replay artifact is invalid or unrecoverable. |

Compatibility codes:

| Code | Meaning |
| :--- | :--- |
| `COMPAT_NORMALIZATION_VERSION_MISMATCH` | Signal normalization version differs from the expected replay contract. |
| `COMPAT_GATING_TAXONOMY_VERSION_MISMATCH` | Gating taxonomy version differs from the expected replay taxonomy. |
| `COMPAT_UNCLASSIFIED_GATING_REASON` | Gating reason is not part of the stable taxonomy. |
| `COMPAT_UNKNOWN_GATING_REASON` | Gating reason is explicitly `UNKNOWN`. |
| `COMPAT_DEPRECATED_GATING_REASON` | Gating reason is known but deprecated for current replay analysis. |
| `COMPAT_GATING_CATEGORY_MISMATCH` | Stored category does not match the taxonomy-derived category. |

Replay trust profile:

| Field | Meaning |
| :--- | :--- |
| `trust_score_pct` | Coarse trust score derived from warning/error/fatal counts. |
| `analysis_allowed` | Whether blocking compatibility issues are absent. |
| `warning_count` / `error_count` / `fatal_count` | Issue counts by severity. |
| `deprecated_semantics_present` | Deprecated gating semantics were encountered. |
| `unknown_semantics_present` | `UNKNOWN` gating semantics were encountered. |
