from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean
from backend.app.db.base import Base

class PaperTrade(Base):
    __tablename__ = "paper_trades"
    id = Column(Integer, primary_key=True, index=True)
    intent_id = Column(String, index=True)
    simulated_fill = Column(Float)
    slippage = Column(Float)
    latency_ms = Column(Float)
    status = Column(String) # FILLED, PARTIAL, MISSED
    filled_qty = Column(Integer)
    remaining_qty = Column(Integer)
    timestamp = Column(DateTime)

class ValidationLog(Base):
    __tablename__ = "validation_logs"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(String, index=True)
    drift = Column(Float)
    predicted_slippage = Column(Float)
    actual_slippage = Column(Float)
    error = Column(Float)
    timestamp = Column(DateTime)

class ExecutionAnomaly(Base):
    __tablename__ = "execution_anomalies"
    id = Column(Integer, primary_key=True, index=True)
    type = Column(String) # LATENCY_SPIKE, DRIFT_BREACH, REPEATED_FAILURES
    severity = Column(String) # WARN, CRITICAL
    action_taken = Column(String) # REDUCE_CONFIDENCE, BLOCK_SYMBOL, KILL_SWITCH
    timestamp = Column(DateTime)
