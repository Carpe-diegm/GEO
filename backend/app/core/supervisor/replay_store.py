import re
import os
import csv
import json
from datetime import datetime
from typing import List, Dict, Any, Optional

class ReplayStore:
    """
    Data access layer for shadow audit history.
    Primary: SQLite DB (when available)
    Fallback: logs/shadow_audit.log file parsing
    """

    LOG_PATH = "logs/shadow_audit.log"

    def __init__(self, db_session=None):
        self.db = db_session
        self._parse_errors = 0   # Tracks corrupted lines

    def get_last_n(self, n: int = 50) -> List[Dict[str, Any]]:
        """Read the last N shadow decisions."""
        if self.db:
            return self._from_db(n=n)
        return self._from_log(n=n)

    def get_by_regime(self, regime: str) -> List[Dict[str, Any]]:
        all_records = self.get_last_n(n=10000)
        return [r for r in all_records if r.get("regime_state") == regime]

    def get_by_status(self, status: str) -> List[Dict[str, Any]]:
        all_records = self.get_last_n(n=10000)
        return [r for r in all_records if r.get("status") == status]

    def get_by_sector(self, sector: str) -> List[Dict[str, Any]]:
        all_records = self.get_last_n(n=10000)
        return [r for r in all_records if r.get("winner") == sector]

    def get_by_session(self, session_id: str) -> List[Dict[str, Any]]:
        all_records = self.get_last_n(n=10000)
        return [r for r in all_records if r.get("session_id") == session_id]

    def export_to_json(self, records: List[Dict[str, Any]], path: str):
        """Export replay dataset to JSON."""
        serializable = []
        for r in records:
            row = dict(r)
            if hasattr(row.get("timestamp"), "isoformat"):
                row["timestamp"] = row["timestamp"].isoformat()
            row["replay_source"] = "log" if not self.db else "db"
            row["replay_integrity"] = "complete" if self._parse_errors == 0 else "partial"
            serializable.append(row)
        with open(path, "w") as f:
            json.dump(serializable, f, indent=2)
        print(f"Exported {len(serializable)} records → {path}")

    def export_to_csv(self, records: List[Dict[str, Any]], path: str):
        """Export replay dataset to CSV."""
        if not records:
            print("No records to export.")
            return
        fieldnames = list(records[0].keys()) + ["replay_source", "replay_integrity"]
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for r in records:
                row = dict(r)
                if hasattr(row.get("timestamp"), "isoformat"):
                    row["timestamp"] = row["timestamp"].isoformat()
                row["replay_source"] = "log" if not self.db else "db"
                row["replay_integrity"] = "complete" if self._parse_errors == 0 else "partial"
                writer.writerow(row)
        print(f"Exported {len(records)} records → {path}")

    def integrity_report(self) -> Dict[str, Any]:
        """Returns parity and integrity metadata for the current log."""
        if not os.path.exists(self.LOG_PATH):
            return {"status": "LOG_MISSING", "total_lines": 0, "parsed": 0, "errors": 0}
        with open(self.LOG_PATH) as f:
            lines = f.readlines()
        records = [self._parse_log_line(l.strip()) for l in lines]
        parsed = [r for r in records if r]
        return {
            "status": "OK" if self._parse_errors == 0 else "PARTIAL",
            "total_lines": len(lines),
            "parsed": len(parsed),
            "parse_errors": self._parse_errors,
            "integrity": "complete" if self._parse_errors == 0 else "partial",
        }

    def _from_log(self, n: int) -> List[Dict[str, Any]]:
        """Parse shadow_audit.log into structured records."""
        if not os.path.exists(self.LOG_PATH):
            return []

        records = []
        with open(self.LOG_PATH, "r") as f:
            lines = f.readlines()

        for line in lines:
            parsed = self._parse_log_line(line.strip())
            if parsed:
                records.append(parsed)

        # Sort by sequence_id (deterministic) then timestamp (legacy fallback)
        records.sort(key=lambda r: (r.get("sequence_id") or 0, r.get("timestamp") or 0))

        return records[-n:]

    def _parse_log_line(self, line: str) -> Optional[Dict[str, Any]]:
        """
        Parses lines of format:
        2026-05-13 10:03:52,123 - Seq=<N> | Sess=<X> | Intent=<X> | Sym=<X> | Winner=<X> | ...
        Also supports legacy lines without Seq/Sess fields.
        """
        try:
            # Extract timestamp
            ts_match = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d+)", line)
            if not ts_match:
                return None
            timestamp_str = ts_match.group(1)
            timestamp = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M:%S,%f")

            def extract(key):
                m = re.search(rf"{key}=([^\s|]+)", line)
                return m.group(1) if m else None

            winner_alpha = extract("Alpha")
            alpha_gap = extract("Gap")
            timing_drift = extract("Drift")
            seq_raw = extract("Seq")
            op_time_ms = extract("OpTimeMs")
            ingest_ms = extract("IngestMs")
            policy_meta = extract("PolicyMeta")
            
            # PolicyMeta may be missing in old logs
            meta_json = {}
            if policy_meta:
                try:
                    import json
                    meta_json = json.loads(policy_meta)
                except Exception:
                    pass

            return {
                "timestamp": timestamp,
                "sequence_id": int(seq_raw) if seq_raw and seq_raw.isdigit() else None,
                "session_id": extract("Sess"),
                "proposal_id": extract("PropId"),
                "policy_version": extract("Policy"),
                "policy_metadata": meta_json,
                "intent_id": extract("Intent"),
                "market_symbol": extract("Sym"),
                "winner": extract("Winner"),
                "winner_alpha": float(winner_alpha) if winner_alpha else None,
                "alpha_gap": float(alpha_gap) if alpha_gap else None,
                "regime_state": extract("Regime"),
                "status": extract("Status"),
                "decision_source": extract("Src"),
                "timing_drift": float(timing_drift.replace("s", "")) if timing_drift else None,
                "operator_response_time_ms": float(op_time_ms) if op_time_ms else None,
                "ingest_latency_ms": float(ingest_ms) if ingest_ms else None,
            }
        except Exception:
            self._parse_errors += 1
            return None

    def _from_db(self, n: int) -> List[Dict[str, Any]]:
        """Query from SQLAlchemy DB session."""
        from backend.app.models.shadow_execution_audit import ShadowExecutionAudit
        rows = (
            self.db.query(ShadowExecutionAudit)
            .order_by(ShadowExecutionAudit.id.desc())
            .limit(n)
            .all()
        )
        return [
            {
                "timestamp": r.timestamp,
                "proposal_id": r.proposal_id,
                "policy_metadata": json.loads(r.policy_metadata_json) if getattr(r, 'policy_metadata_json', None) else {},
                "intent_id": r.intent_id,
                "market_symbol": r.market_symbol,
                "winner": r.winner_sector,
                "winner_alpha": r.winner_alpha,
                "alpha_gap": r.alpha_gap,
                "regime_state": r.regime,
                "status": r.decision_status,
                "decision_source": r.decision_source,
                "timing_drift": r.timing_drift,
                "confidence_bucket": r.confidence_bucket,
                "supervisor_state": r.supervisor_state,
                "telecom_share_pct": r.telecom_share_pct,
                "it_share_pct": r.it_share_pct,
                "operator_response_time_ms": r.operator_response_time_ms,
                "ingest_latency_ms": r.ingest_latency_ms,
            }
            for r in reversed(rows)
        ]
