from datetime import datetime, timezone
from typing import Dict, Any, Optional

FEATURE_VERSION = "v1.0"

class FeatureStoreManager:
    @staticmethod
    def construct_feature_row(symbol: str, source_timestamp: datetime, indicators: Dict[str, Any], regime: str, news_score: float) -> Dict[str, Any]:
        """
        Temporal Integrity Feature Store insertion logic.
        """
        return {
            "symbol": symbol,
            "source_timestamp": source_timestamp,
            "created_at": datetime.now(timezone.utc),
            "feature_version": FEATURE_VERSION,
            "sma20": indicators.get("sma20"),
            "sma50": indicators.get("sma50"),
            "rsi": indicators.get("rsi"),
            "atr": indicators.get("atr"),
            "volatility": indicators.get("volatility"),
            "regime": regime,
            "news_score": news_score
        }

    @staticmethod
    def fetch_latest_valid_feature(symbol: str, decision_timestamp: datetime, expected_version: str = FEATURE_VERSION) -> Optional[Dict[str, Any]]:
        """
        Temporal Integrity Guard: Only fetch rows where source_timestamp <= decision_timestamp.
        Must match expected_version.
        (Stub for DB query)
        """
        # DB Query Stub: SELECT * FROM feature_store WHERE symbol=symbol AND source_timestamp <= decision_timestamp AND feature_version == expected_version ORDER BY source_timestamp DESC LIMIT 1
        return {"symbol": symbol, "feature_version": expected_version, "valid": True}
