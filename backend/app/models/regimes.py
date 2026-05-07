from sqlalchemy import Column, Integer, String, Float, Date
from backend.app.db.base import Base

class Regime(Base):
    __tablename__ = "regimes"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, index=True)
    regime = Column(String)
    confidence = Column(Float)
    method = Column(String)
