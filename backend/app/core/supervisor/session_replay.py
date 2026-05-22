import time
from typing import List, Dict, Any

class SessionReplay:
    """
    Chronological event printer for shadow audit history.
    """

    REGIME_COLORS = {
        "NORMAL": "\033[92m",    # Green
        "VOLATILE": "\033[93m",  # Yellow
        "STRESSED": "\033[91m",  # Red
        "UNKNOWN": "\033[90m",   # Gray
    }
    STATUS_COLORS = {
        "FILLED": "\033[92m",
        "BLOCKED": "\033[91m",
        "ERROR": "\033[91m",
        "SUPPRESSED": "\033[93m",
        "KILLED": "\033[91m",
        "RATE_LIMITED": "\033[93m",
    }
    RESET = "\033[0m"

    def __init__(self, records: List[Dict[str, Any]], playback_speed: float = 0.0):
        """
        Args:
            records: List of decision records from ReplayStore.
            playback_speed: Seconds to sleep between events (0 = instant).
        """
        self.records = records
        self.playback_speed = playback_speed

    def run(self):
        if not self.records:
            print("No shadow records found to replay.")
            return

        print(f"\n{'='*64}")
        print(f" GEO REPLAY ENGINE — {len(self.records)} Events")
        print(f"{'='*64}")

        for i, r in enumerate(self.records, 1):
            self._print_event(i, r)
            if self.playback_speed > 0:
                time.sleep(self.playback_speed)

        print(f"\n{'='*64}")
        print(f" END OF REPLAY")
        print(f"{'='*64}\n")

    def _print_event(self, index: int, r: Dict[str, Any]):
        ts = r.get("timestamp")
        ts_str = ts.strftime("%H:%M:%S.%f")[:12] if hasattr(ts, 'strftime') else str(ts)

        regime = r.get("regime_state", "UNKNOWN")
        regime_color = self.REGIME_COLORS.get(regime, self.RESET)

        status = r.get("status", "UNKNOWN")
        status_color = self.STATUS_COLORS.get(status, self.RESET)

        # Phase 21 Formatting
        if status == "PENDING_APPROVAL":
            status_color = "\033[93m" # Yellow
            status = "[QUEUED]"
        elif status == "HUMAN_APPROVED":
            status_color = "\033[92m" # Green
            status = "[APPROVED]"
        elif status == "HUMAN_REJECTED":
            status_color = "\033[91m" # Red
            status = "[REJECTED]"
        elif status == "APPROVAL_TIMEOUT":
            status_color = "\033[95m" # Magenta
            status = "[TIMED_OUT]"

        winner = r.get("winner") or "NONE"
        alpha = r.get("winner_alpha")
        alpha_str = f"{alpha:.2f}" if alpha else "N/A"
        gap = r.get("alpha_gap")
        gap_str = f"{gap:.2f}" if gap is not None else "N/A"
        drift = r.get("timing_drift")
        drift_str = f"{drift:.4f}s" if drift is not None else "N/A"
        prop_id = r.get("proposal_id")
        
        prop_str = f" | PropID: {prop_id[-8:]}" if prop_id else ""

        print(
            f"[{index:04d}] {ts_str} | "
            f"Regime: {regime_color}{regime:<10}{self.RESET} | "
            f"Winner: {winner:<8} | "
            f"Alpha: {alpha_str:>6} bps | "
            f"Gap: {gap_str:>5} | "
            f"Drift: {drift_str:>8} | "
            f"Status: {status_color}{status:<12}{self.RESET}{prop_str}"
        )
