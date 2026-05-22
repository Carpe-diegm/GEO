"""
Phase 22.3 — GEO Policy Comparator CLI
Analyzes historical shadow sessions and outputs a comparative metrics matrix.
Supports markdown artifact export for institutional research reviews.

Usage:
    PYTHONPATH=. python3 backend/scratch/compare_policies.py --last 1000
    PYTHONPATH=. python3 backend/scratch/compare_policies.py --last 1000 --export-md report.md
"""
import argparse
from typing import Dict, Any
from backend.app.core.supervisor.replay_store import ReplayStore
from backend.app.core.supervisor.policy_comparator import PolicyComparator

def render_matrix(results: Dict[str, Any]) -> str:
    if not results:
        return "No policy records found."

    policies = sorted(list(results.keys()))
    
    # Table Builder
    lines = []
    
    # Header
    header = f"| Metric | " + " | ".join([f"{p:^15}" for p in policies]) + " |"
    sep = f"|--------|" + "|".join(["-" * 17 for _ in policies]) + "|"
    lines.append(header)
    lines.append(sep)

    def add_row(metric_name, domain_key, metric_key, fmt):
        row = f"| {metric_name:<20} | "
        for p in policies:
            val = results[p][domain_key][metric_key]
            row += f"{fmt.format(val):^15} | "
        lines.append(row)

    lines.append(f"| **POLICY BEHAVIOR**  | " + " | ".join([" "*15 for _ in policies]) + " |")
    add_row("Total Intents", "policy_behavior", "total_intents", "{:d}")
    add_row("Proposals/hr", "policy_behavior", "proposal_frequency_per_hr", "{:.1f}")
    add_row("Suppression Rate", "policy_behavior", "suppression_rate", "{:.1%}")

    lines.append(f"| **GOVERNANCE**       | " + " | ".join([" "*15 for _ in policies]) + " |")
    add_row("Acceptance Rate", "governance_impact", "governance_acceptance_rate", "{:.1%}")
    add_row("Rejection Rate", "governance_impact", "human_rejection_rate", "{:.1%}")
    add_row("Timeout Rate", "governance_impact", "timeout_rate", "{:.1%}")
    add_row("Operator Load/hr", "governance_impact", "operator_load_per_hr", "{:.1f}")

    lines.append(f"| **OPERATIONAL**      | " + " | ".join([" "*15 for _ in policies]) + " |")
    add_row("Avg Queue Wait (ms)", "operational_stability", "avg_queue_wait_ms", "{:.1f}")
    add_row("P90 Queue Wait (ms)", "operational_stability", "p90_queue_wait_ms", "{:.1f}")
    add_row("Avg Drift (s)", "operational_stability", "avg_timing_drift_s", "{:.4f}")
    
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="GEO Policy Comparison Engine")
    parser.add_argument("--last", type=int, default=1000, help="Analyze last N records")
    parser.add_argument("--export-md", type=str, default=None, help="Export comparison matrix to Markdown")
    args = parser.parse_args()

    store = ReplayStore(db_session=None)
    records = store.get_last_n(n=args.last)

    if not records:
        print("No shadow audit records found.")
        return

    comparator = PolicyComparator(records)
    results = comparator.compare()

    matrix_str = render_matrix(results)
    
    print("\n" + "=" * 64)
    print(" GEO POLICY COMPARISON MATRIX")
    print("=" * 64 + "\n")
    print(matrix_str)
    print("\n" + "=" * 64 + "\n")

    if args.export_md:
        with open(args.export_md, "w") as f:
            f.write("# GEO Policy Comparison Research Report\n\n")
            f.write(f"Generated from last {args.last} replay records.\n\n")
            f.write("## Comparison Matrix\n\n")
            f.write(matrix_str)
            f.write("\n\n## Policy Configurations\n\n")
            for p, metrics in results.items():
                f.write(f"### Policy: `{p}`\n```json\n")
                import json
                f.write(json.dumps(metrics.get("metadata", {}), indent=2))
                f.write("\n```\n")
        print(f"Exported research artifact to {args.export_md}")


if __name__ == "__main__":
    main()
