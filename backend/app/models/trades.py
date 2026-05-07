from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from backend.app.db.base import Base

class Trade(Base):
    __tablename__ = "trades"
    
    trade_id = Column(String, primary_key=True)
    decision_id = Column(String, index=True)
    symbol = Column(String, index=True)
    
    entry_price = Column(Float)
    exit_price = Column(Float)
    entry_timestamp = Column(DateTime)
    exit_timestamp = Column(DateTime)
    holding_period_seconds = Column(Integer)
    
    entry_regime = Column(String)
    
    slippage_entry = Column(Float)
    slippage_exit = Column(Float)
    latency_breakdown = Column(JSONB)
    
    realized_pnl = Column(Float)
    
    mae = Column(Float) # Max Adverse Excursion
    mfe = Column(Float) # Max Favorable Excursion
    max_drawdown_during_trade = Column(Float)
    
    reason_codes = Column(JSONB)
    status = Column(String) # OPEN, CLOSED, REJECTED, MISSED
