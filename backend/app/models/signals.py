from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean
from sqlalchemy.dialects.postgresql import JSONB
from backend.app.db.base import Base

class Signal(Base):
    __tablename__ = "signals"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    timestamp = Column(DateTime, index=True)
    timeframe = Column(String)
    signal_type = Column(String)
    strength = Column(Float)
    metadata_ = Column("metadata", JSONB)
    active = Column(Boolean, default=True)
    expires_at = Column(DateTime)
