from sqlalchemy import Column, Integer, String, Float
from backend.app.db.base import Base

class PaperTrade(Base):
    __tablename__ = "paper_trades"

    id = Column(Integer, primary_key=True)
    intent_id = Column(String)
    fill_price = Column(Float)
    slippage = Column(Float)
    latency = Column(Integer)

class ValidationLog(Base):
    __tablename__ = "validation_logs"

    id = Column(Integer, primary_key=True)
    drift = Column(Float)
    confidence_penalty = Column(Float)
    reason = Column(String)

class ExecutionAnomaly(Base):
    __tablename__ = "execution_anomalies"

    id = Column(Integer, primary_key=True)
    type = Column(String)
    severity = Column(String)
