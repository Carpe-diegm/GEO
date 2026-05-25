import argparse
import sys
import os

from tests.geo_test_platform.orchestrator import Orchestrator
from tests.geo_test_platform.event_bus import OutputMode

def main():
    parser = argparse.ArgumentParser(description="GEO Testing Platform CLI")
    subparsers = parser.add_subparsers(dest="command")
    
    run_parser = subparsers.add_parser("run", help="Run a verification profile")
    run_parser.add_argument("--profile", required=True, help="Profile name (e.g., default, chaos-heavy)")
    run_parser.add_argument("--format", choices=["stdout", "jsonl"], default="stdout")
    
    report_parser = subparsers.add_parser("report", help="Generate report")
    
    args = parser.parse_args()
    
    if args.command == "run":
        profile_file = f"tests/geo_test_platform/profiles/{args.profile}.yaml"
        if not os.path.exists(profile_file):
            print(f"Error: Profile '{args.profile}' not found at {profile_file}")
            sys.exit(1)
            
        mode = OutputMode.JSONL if args.format == "jsonl" else OutputMode.STDOUT
        orchestrator = Orchestrator(profile_path=profile_file, output_mode=mode)
        orchestrator.run()
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
