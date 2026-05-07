from sqlalchemy import Column, Integer, String, Float, DateTime
from backend.app.db.base import Base

class Indicator(Base):
    __tablename__ = "indicators"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    timestamp = Column(DateTime, index=True)
    timeframe = Column(String)
    sma_20 = Column(Float)
    sma_50 = Column(Float)
    rsi_14 = Column(Float)
    atr_14 = Column(Float)
