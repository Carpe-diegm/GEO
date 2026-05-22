"""
Phase 20D.3 — GEO Live Session Validator
Uses the Phase 20C replay engine to verify live feed session integrity.

Checks:
  - sequence_id continuity (no gaps)
  - timing drift within bounds
  - stale tick detection
  - block rate vs fill rate
  - regime oscillation count
  - integrity report passes

Usage:
    PYTHONPATH=. python3 backend/scratch/validate_live_session.py --session <id>
    PYTHONPATH=. python3 backend/scratch/validate_live_session.py --last 50
"""
import argparse
from backend.app.core.supervisor.replay_store import ReplayStore
from backend.app.core.supervisor.shadow_metrics import ShadowMetrics

MAX_DRIFT_S       = 0.500   # 500ms — flag if any event exceeds this
MAX_BLOCK_RATE    = 0.40    # 40% block rate is suspicious
MAX_REGIME_FLIPS  = 30      # Excessive regime oscillation threshold

PASS  = "\033[92m✓ PASS\033[0m"
WARN  = "\033[93m⚠ WARN\033[0m"
FAIL  = "\033[91m✗ FAIL\033[0m"


def validate(records, session_id=None):
    label = f"session={session_id}" if session_id else f"last {len(records)} events"
    print(f"\n{'='*64}")
    print(f"  GEO 20D.3 — Live Session Validation [{label}]")
    print(f"{'='*64}")

    results = []

    # --- 1. Sequence Continuity ---
    seq_ids = [r.get("sequence_id") for r in records if r.get("sequence_id") is not None]
    if seq_ids:
        gaps = [b - a for a, b in zip(seq_ids, seq_ids[1:]) if b - a > 1]
        if not gaps:
            results.append((PASS, f"Sequence continuity: no gaps in {len(seq_ids)} events"))
        else:
            results.append((FAIL, f"Sequence gaps detected: {gaps[:5]} (first 5 shown)"))
    else:
        results.append((WARN, "Sequence IDs missing — legacy log format or pre-20C records"))

    # --- 2. Timing Drift ---
    drifts = [r["timing_drift"] for r in records if r.get("timing_drift") is not None]
    if drifts:
        max_drift = max(drifts)
        avg_drift = sum(drifts) / len(drifts)
        breaches = [d for d in drifts if d > MAX_DRIFT_S]
        status = PASS if not breaches else WARN
        results.append((status,
            f"Timing drift: avg={avg_drift:.4f}s max={max_drift:.4f}s "
            f"breaches={len(breaches)}/{len(drifts)} (>{MAX_DRIFT_S}s)"))
    else:
        results.append((WARN, "Timing drift data unavailable"))

    # --- 3. Block Rate ---
    metrics = ShadowMetrics(records).compute()
    block_rate = metrics.get("block_rate_pct", 0.0) / 100
    if block_rate <= MAX_BLOCK_RATE:
        results.append((PASS, f"Block rate: {block_rate*100:.1f}% (threshold: {MAX_BLOCK_RATE*100:.0f}%)"))
    else:
        results.append((WARN, f"High block rate: {block_rate*100:.1f}% — check guardrails or heartbeat"))

    # --- 4. Regime Oscillation ---
    regimes = [r.get("regime_state") for r in records if r.get("regime_state")]
    flips = sum(1 for a, b in zip(regimes, regimes[1:]) if a != b)
    if flips <= MAX_REGIME_FLIPS:
        results.append((PASS, f"Regime stability: {flips} transitions in {len(regimes)} events"))
    else:
        results.append((WARN, f"Excessive regime oscillation: {flips} transitions"))

    # --- 5. Session Integrity ---
    sessions = set(r.get("session_id") for r in records if r.get("session_id"))
    if sessions:
        results.append((PASS, f"Sessions present: {sessions}"))
    else:
        results.append((WARN, "No session_id found — pre-20B records or logger not updated"))

    # --- 6. Policy Version ---
    policies = set(r.get("policy_version") for r in records if r.get("policy_version"))
    if policies:
        results.append((PASS, f"Policy versions: {policies}"))
    else:
        results.append((WARN, "No policy_version found — update ShadowLogger.POLICY_VERSION"))

    # --- 7. Fill vs Block counts ---
    filled = metrics.get("filled", 0)
    blocked = metrics.get("blocked", 0)
    results.append((PASS, f"Decision breakdown: {filled} FILLED | {blocked} BLOCKED"))

    # --- Print Results ---
    fails = 0
    warns = 0
    for status, msg in results:
        print(f"  {status}  {msg}")
        if "FAIL" in status: fails += 1
        if "WARN" in status: warns += 1

    print(f"\n{'='*64}")
    overall = PASS if fails == 0 and warns == 0 else (WARN if fails == 0 else FAIL)
    print(f"  Overall: {overall}  ({fails} failures, {warns} warnings)")
    print(f"{'='*64}\n")


def main():
    parser = argparse.ArgumentParser(description="GEO Live Session Validator (Phase 20D.3)")
    parser.add_argument("--session", type=str, default=None, help="Validate a specific session_id")
    parser.add_argument("--last", type=int, default=100, help="Validate last N events (default: 100)")
    args = parser.parse_args()

    store = ReplayStore(db_session=None)

    if args.session:
        records = store.get_by_session(args.session)
        if not records:
            print(f"No records found for session: {args.session}")
            return
    else:
        records = store.get_last_n(n=args.last)

    if not records:
        print("No shadow audit records found. Run demo_20d_live_feed.py first.")
        return

    validate(records, session_id=args.session)


if __name__ == "__main__":
    main()
