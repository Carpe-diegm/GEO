from typing import List, Dict, Any

class CalibrationReporter:
    @staticmethod
    def validate_calibration(predictions: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        predictions: list of {"predicted": float, "outcome": 1 or 0}
        """
        bins = [(0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0)]
        report = {}
        ece = 0.0
        total_samples = len(predictions)

        for b_min, b_max in bins:
            bin_preds = [p for p in predictions if b_min <= p["predicted"] < b_max]
            n = len(bin_preds)
            if n == 0:
                continue
                
            avg_pred = sum(p["predicted"] for p in bin_preds) / n
            actual_win_rate = sum(p["outcome"] for p in bin_preds) / n
            
            bin_name = f"{b_min:.1f}-{b_max:.1f}"
            report[bin_name] = {
                "samples": n,
                "avg_predicted": round(avg_pred, 3),
                "actual_win_rate": round(actual_win_rate, 3),
                "error": round(abs(avg_pred - actual_win_rate), 3)
            }
            
            # Weighted error for ECE
            ece += (n / total_samples) * abs(avg_pred - actual_win_rate)

        report["ECE"] = round(ece, 4)
        return report
