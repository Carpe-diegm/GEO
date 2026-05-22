"""
Phase 20C — GEO Replay Engine CLI
Usage:
    PYTHONPATH=. python3 backend/scratch/replay_shadow_session.py [OPTIONS]

Options:
    --last N           Most recent N events (default: 50)
    --regime X         Filter: NORMAL, VOLATILE, STRESSED
    --sector X         Filter: TELECOM, IT
    --status X         Filter: FILLED, BLOCKED, KILLED, RATE_LIMITED...
    --session X        Filter by session_id
    --speed S          Playback seconds between events (default: 0 = instant)
    --metrics-only     Show only aggregate metrics
    --export path.json Export to JSON file
    --export-csv p.csv Export to CSV file
    --integrity        Show log integrity report only
    --operator-stats   Show Phase 21 Operational Analytics
"""
import argparse
import time
from backend.app.core.supervisor.replay_store import ReplayStore
from backend.app.core.supervisor.session_replay import SessionReplay
from backend.app.core.supervisor.shadow_metrics import ShadowMetrics
from backend.app.core.supervisor.operational_metrics import OperationalMetrics

def main():
    parser = argparse.ArgumentParser(description="GEO Shadow Session Replay Engine")
    parser.add_argument("--last", type=int, default=50, help="Events to load (default: 50)")
    parser.add_argument("--regime", type=str, default=None, help="Filter by regime: NORMAL, VOLATILE, STRESSED")
    parser.add_argument("--sector", type=str, default=None, help="Filter by winner sector: TELECOM, IT")
    parser.add_argument("--status", type=str, default=None, help="Filter by status: FILLED, BLOCKED, KILLED...")
    parser.add_argument("--session", type=str, default=None, help="Filter by session_id")
    parser.add_argument("--speed", type=float, default=0.0, help="Playback speed (seconds/event, 0 = instant)")
    parser.add_argument("--metrics-only", action="store_true", help="Show only aggregate metrics")
    parser.add_argument("--export", type=str, default=None, metavar="PATH", help="Export to JSON file")
    parser.add_argument("--export-csv", type=str, default=None, metavar="PATH", help="Export to CSV file")
    parser.add_argument("--integrity", action="store_true", help="Show log integrity report only")
    parser.add_argument("--operator-stats", action="store_true", help="Show Phase 21 Operational Analytics")
    args = parser.parse_args()

    store = ReplayStore(db_session=None)

    # Integrity report mode
    if args.integrity:
        report = store.integrity_report()
        print("\n=== GEO Replay Integrity Report ===")
        for k, v in report.items():
            print(f"  {k:<20}: {v}")
        return

    # Load records
    records = store.get_last_n(n=args.last)

    if not records:
        print("\nNo shadow audit records found.")
        print("Run: PYTHONPATH=. python3 -u backend/scratch/demo_live_shadow.py")
        print("Then check: logs/shadow_audit.log")
        return

    # Apply filters
    if args.regime:
        records = [r for r in records if r.get("regime_state") == args.regime.upper()]
    if args.sector:
        records = [r for r in records if r.get("winner") == args.sector.upper()]
    if args.status:
        records = [r for r in records if r.get("status") == args.status.upper()]
    if args.session:
        records = [r for r in records if r.get("session_id") == args.session]

    print(f"\nLoaded {len(records)} shadow records", end="")
    filters = []
    if args.regime:  filters.append(f"regime={args.regime.upper()}")
    if args.sector:  filters.append(f"sector={args.sector.upper()}")
    if args.status:  filters.append(f"status={args.status.upper()}")
    if args.session: filters.append(f"session={args.session}")
    if filters:
        print(f" [{', '.join(filters)}]", end="")
    print()

    # Export modes
    if args.export:
        store.export_to_json(records, args.export)
        return
    if args.export_csv:
        store.export_to_csv(records, args.export_csv)
        return

    # Replay Timeline
    if not args.metrics_only:
        replayer = SessionReplay(records, playback_speed=args.speed)
        replayer.run()

    # Aggregate Metrics
    metrics = ShadowMetrics(records)
    metrics.print_report()

    # Phase 21: Operational Stats
    if args.operator_stats:
        op_metrics = OperationalMetrics(records).compute()
        print("\n" + "=" * 40)
        print(" PHASE 21 OPERATIONAL ANALYTICS")
        print("=" * 40)
        
        print("\n[Governance Bottlenecks]")
        gb = op_metrics["governance_bottlenecks"]
        print(f"  Approval Rate : {gb['approval_rate']*100:.1f}%")
        print(f"  Rejection Rate: {gb['human_rejection_rate']*100:.1f}%")
        print(f"  Timeout Rate  : {gb['timeout_rate']*100:.1f}%")
        
        print("\n[Operator Latency (Human)]")
        lat = op_metrics["latency"]
        print(f"  Avg Response : {lat['avg_operator_ms']:.0f} ms")
        print(f"  Max Response : {lat['max_operator_ms']:.0f} ms")
        print(f"  Avg Queue Wait: {lat['avg_timeout_ms']:.0f} ms (timeouts)")
        
        print("\n[System Stability]")
        sys_m = op_metrics["system"]
        print(f"  Avg Feed Ingest: {sys_m['avg_ingest_ms']:.1f} ms")
        print(f"  Max Feed Ingest: {sys_m['max_ingest_ms']:.1f} ms")
        print("=" * 40)

if __name__ == "__main__":
    main()
