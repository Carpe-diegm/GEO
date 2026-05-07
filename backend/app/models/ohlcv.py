from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean
from backend.app.db.base import Base

class OhlcvRaw(Base):
    __tablename__ = "ohlcv_raw"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    timestamp = Column(DateTime, index=True)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)
    volume = Column(Float)
    source = Column(String)
    ingested_at = Column(DateTime)

class OhlcvClean(Base):
    __tablename__ = "ohlcv_clean"
    # Note: Make this a Timescale hypertable after migration

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    timestamp = Column(DateTime, index=True)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)
    volume = Column(Float)
    timeframe = Column(String)
    validated = Column(Boolean, default=False)
    source_latency_ms = Column(Integer)
