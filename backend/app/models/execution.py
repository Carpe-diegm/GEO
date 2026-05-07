from sqlalchemy import Column, Integer, String, Float, DateTime
from backend.app.db.base import Base
from datetime import datetime, timezone, timedelta

class TradeIntent(Base):
    __tablename__ = "trade_intents"
    
    intent_id = Column(String, primary_key=True)
    decision_id = Column(String, index=True, unique=True)
    symbol = Column(String, index=True)
    action = Column(String) # BUY / SELL
    qty = Column(Integer)
    decision_price = Column(Float)
    
    status = Column(String, default="CREATED") # CREATED, APPROVED, REJECTED, EXECUTED, EXPIRED
    
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime) # Crucial: Expiry prevents stale execution
    
    client_order_id = Column(String, index=True, unique=True) # Idempotency Key
    
    def is_expired(self, current_time: datetime = None) -> bool:
        if not current_time:
            current_time = datetime.now(timezone.utc)
        return current_time > self.expires_at
