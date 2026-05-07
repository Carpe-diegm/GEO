from sqlalchemy import Column, Integer, String, Float, DateTime
from backend.app.db.base import Base

class MarketSnapshot(Base):
    __tablename__ = "market_snapshot"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(String, index=True)
    symbol = Column(String, index=True)
    bid = Column(Float)
    ask = Column(Float)
    ltp = Column(Float)
    volume = Column(Integer)
    timestamp = Column(DateTime)

class LiveValidation(Base):
    __tablename__ = "live_validation"
    decision_id = Column(String, primary_key=True)
    symbol = Column(String, index=True)
    predicted_direction = Column(String)
    entry_price = Column(Float)
    price_1m = Column(Float)
    price_5m = Column(Float)
    price_15m = Column(Float)
    outcome = Column(String) # WIN / LOSS / NEUTRAL

class ExecutionDrift(Base):
    __tablename__ = "execution_drift"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(String, index=True)
    simulated_price = Column(Float)
    actual_market_price = Column(Float)
    drift = Column(Float)
