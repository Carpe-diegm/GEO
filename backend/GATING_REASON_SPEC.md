# Gating Reason Spec

This document defines the stable taxonomy for allocator and sector-policy gating reasons.

`gating_reason` is replay lineage, not free text. New values must be added deliberately and kept backward compatible for historical analytics.

Current taxonomy version: `gating_taxonomy_v1`

## 1. Current Stable Values

| Reason | Category | Meaning |
| :--- | :--- | :--- |
| `ELIGIBLE` | PASS | Observer identified opportunity and all policy gates passed. |
| `OBSERVER_NOT_ELIGIBLE` | OBSERVER_BLOCKED | Sector observer did not identify an actionable opportunity. |
| `REGIME_BLOCKED_STRESSED` | REGIME_BLOCKED | Smoothed regime is `STRESSED`. |
| `SESSION_CLOSED_TELECOM_WINDOW` | SESSION_CLOSED | Telecom-specific expansion window is closed. |
| `SESSION_CLOSED_MARKET_PHASE` | SESSION_CLOSED | Current market phase is incompatible with the sector policy. |
| `UNKNOWN` | UNKNOWN | Signal did not pass through a known normalization path. This should not appear in production manager output. |
| `UNCLASSIFIED` | UNKNOWN | External or legacy value could not be mapped into the stable taxonomy. This is an explicit quarantine value, not a production reason. |
| `INTERNAL_ERROR` | INTERNAL_ERROR | Policy evaluation failed due to an internal system error. This should trigger operational review. |

## 2. Naming Rules

Use deterministic enum-like names:

```text
CATEGORY_SPECIFIC_REASON
```

Examples:
- `REGIME_BLOCKED_STRESSED`
- `SESSION_CLOSED_TELECOM_WINDOW`
- `LIQUIDITY_BLOCKED_LOW_VOLUME`
- `CONCENTRATION_BLOCKED_SECTOR_CAP`
- `POLICY_SUPPRESSED_LOW_CONFIDENCE`

Do not use ad hoc prose, timestamps, or parameterized strings as gating reasons.

## 3. Category Extraction

Reason categories are stable aggregation keys for analytics and dashboards.

| Category | Included Reasons |
| :--- | :--- |
| `PASS` | `ELIGIBLE` |
| `OBSERVER_BLOCKED` | `OBSERVER_NOT_ELIGIBLE` |
| `REGIME_BLOCKED` | `REGIME_BLOCKED_*` |
| `SESSION_CLOSED` | `SESSION_CLOSED_*` |
| `INTERNAL_ERROR` | `INTERNAL_ERROR` |
| `UNKNOWN` | `UNKNOWN`, `UNCLASSIFIED` |

Runtime helpers must return these stable categories rather than deriving categories independently in dashboards or research scripts.

## 4. Unknown Handling

Unknown behavior is explicit:
- `UNKNOWN` means the signal did not pass through a known normalization path.
- `UNCLASSIFIED` means an external or legacy string could not be mapped into the taxonomy.
- `INTERNAL_ERROR` means policy evaluation failed and should be treated as an operational fault.

Do not silently coerce arbitrary strings to `UNKNOWN`; use `UNCLASSIFIED` so taxonomy escapes remain visible.

## 5. Stability Rules

| Change Type | Allowed? | Replay Impact |
| :--- | :--- | :--- |
| Add enum | Yes | Low if the taxonomy version is preserved and old values keep their meaning. |
| Add category | Yes | Medium; dashboards and research grouping must explicitly adopt it. |
| Rename enum | Avoid | High; historical analytics may split the same meaning across two labels. |
| Remove enum | Avoid | High; historical replay may lose semantic mapping. |
| Recategorize enum | Avoid | High; aggregate historical comparisons change meaning. |
| Redefine enum meaning | No | Severe; this invalidates semantic replay. |

If a rename, removal, recategorization, or semantic redefinition is unavoidable, create a new `gating_taxonomy_version` and preserve compatibility mapping for old values.

## 6. Replay Requirement

Given the same observer output, source metrics, sector policy, and normalization version, the same `gating_reason` must be produced.

Given the same `gating_reason` and `gating_taxonomy_version`, the same category must be produced.

If policy semantics change, update `policy_version` or `normalization_version`; do not silently redefine an existing reason.

If taxonomy semantics change, update `gating_taxonomy_version`; do not silently recategorize an existing reason.
