from sqlalchemy import Column, Integer, String, Float, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from backend.app.db.base import Base

class Decision(Base):
    __tablename__ = "decisions"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    action = Column(String)
    confidence = Column(Float)
    risk_level = Column(String)
    reason_codes = Column(JSONB)
    input_snapshot = Column(JSONB)
    version = Column(String)
    created_at = Column(DateTime)
