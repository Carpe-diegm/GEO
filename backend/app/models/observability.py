from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from backend.app.db.base import Base

class FeatureStore(Base):
    __tablename__ = "feature_store"
    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    source_timestamp = Column(DateTime, index=True)
    created_at = Column(DateTime)
    feature_version = Column(String)
    sma20 = Column(Float)
    sma50 = Column(Float)
    rsi = Column(Float)
    atr = Column(Float)
    volatility = Column(Float)
    regime = Column(String)

class DecisionTrace(Base):
    __tablename__ = "decision_trace"
    decision_id = Column(String, primary_key=True)
    symbol = Column(String, index=True)
    timestamp = Column(DateTime, index=True)
    raw_feature_ref = Column(Integer, ForeignKey("feature_store.id"))
    raw_event_ids = Column(JSONB)
    portfolio_snapshot = Column(JSONB)
    decision_latency_ms = Column(Float)
    engine_version = Column(String)
    indicator_version = Column(String)
    strategy_version = Column(String)
    decision_input_hash = Column(String, index=True) # Must match on replay
    action = Column(String)
    confidence = Column(Float)
    reason_codes = Column(JSONB)

class ConfidenceTracking(Base):
    __tablename__ = "confidence_tracking"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(String, ForeignKey("decision_trace.decision_id"))
    predicted_confidence = Column(Float)
    actual_outcome = Column(String) # WIN / LOSS
    timestamp = Column(DateTime)
    calibration_status = Column(String) # TRAINING, STABLE, FROZEN

class SystemMetrics(Base):
    __tablename__ = "system_metrics"
    id = Column(Integer, primary_key=True, index=True)
    component = Column(String)
    latency_ms = Column(Float)
    timestamp = Column(DateTime, index=True)

class Alerts(Base):
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True, index=True)
    alert_type = Column(String, index=True) # DATA_STALE, DRIFT_HIGH, LATENCY_BREACH, RISK_KILL_SWITCH
    severity = Column(String)
    message = Column(String)
    timestamp = Column(DateTime, index=True)
    resolved = Column(Boolean, default=False)
