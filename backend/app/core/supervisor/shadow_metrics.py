from typing import List, Dict, Any
from collections import Counter

class ShadowMetrics:
    """
    Aggregate analytics engine over replayed shadow sessions.
    """

    def __init__(self, records: List[Dict[str, Any]]):
        self.records = records
        self.filled = [r for r in records if r.get("status") == "FILLED"]
        self.blocked = [r for r in records if r.get("status") not in ("FILLED", None)]

    def compute(self) -> Dict[str, Any]:
        if not self.records:
            return {}

        n_total = len(self.records)
        n_filled = len(self.filled)
        n_blocked = len(self.blocked)

        alphas = [r["winner_alpha"] for r in self.filled if r.get("winner_alpha")]
        total_alpha = sum(alphas)
        avg_alpha = total_alpha / len(alphas) if alphas else 0.0
        max_alpha = max(alphas) if alphas else 0.0
        min_alpha = min(alphas) if alphas else 0.0

        drifts = [r["timing_drift"] for r in self.records if r.get("timing_drift") is not None]
        avg_drift = sum(drifts) / len(drifts) if drifts else 0.0
        max_drift = max(drifts) if drifts else 0.0

        sector_wins = Counter(r.get("winner") for r in self.filled)
        regime_dist = Counter(r.get("regime_state") for r in self.records)
        block_reasons = Counter(r.get("status") for r in self.blocked)

        return {
            "total_events": n_total,
            "filled": n_filled,
            "blocked": n_blocked,
            "block_rate_pct": round(100 * n_blocked / n_total, 1) if n_total else 0.0,
            "total_alpha_bps": round(total_alpha, 2),
            "avg_alpha_bps": round(avg_alpha, 2),
            "max_alpha_bps": round(max_alpha, 2),
            "min_alpha_bps": round(min_alpha, 2),
            "alpha_per_slot": round(total_alpha / n_filled, 2) if n_filled else 0.0,
            "sector_win_split": dict(sector_wins),
            "regime_distribution": dict(regime_dist),
            "block_breakdown": dict(block_reasons),
            "avg_timing_drift_s": round(avg_drift, 5),
            "max_timing_drift_s": round(max_drift, 5),
        }

    def print_report(self):
        m = self.compute()
        if not m:
            print("No metrics available (empty dataset).")
            return

        print(f"\n{'='*64}")
        print(f" GEO SHADOW SESSION METRICS")
        print(f"{'='*64}")
        print(f"  Total Events        : {m['total_events']}")
        print(f"  Filled Decisions    : {m['filled']}")
        print(f"  Blocked/Other       : {m['blocked']} ({m['block_rate_pct']}%)")
        print(f"  Total Alpha Captured: {m['total_alpha_bps']} bps")
        print(f"  Avg Alpha / Decision: {m['avg_alpha_bps']} bps")
        print(f"  Alpha / Slot (Eff.) : {m['alpha_per_slot']} bps")
        print(f"  Alpha Range         : [{m['min_alpha_bps']}, {m['max_alpha_bps']}] bps")
        print(f"\n  Sector Win Split    :")
        for sector, count in m['sector_win_split'].items():
            bar = "█" * count
            print(f"    {sector:<12}: {count:>4}  {bar}")
        print(f"\n  Regime Distribution :")
        for regime, count in m['regime_distribution'].items():
            print(f"    {regime:<12}: {count:>4} events")
        if m['block_breakdown']:
            print(f"\n  Block Breakdown     :")
            for reason, count in m['block_breakdown'].items():
                print(f"    {reason:<22}: {count:>4}")
        print(f"\n  Avg Timing Drift    : {m['avg_timing_drift_s']} s")
        print(f"  Max Timing Drift    : {m['max_timing_drift_s']} s")
        print(f"{'='*64}\n")
