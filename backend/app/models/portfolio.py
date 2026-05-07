from sqlalchemy import Column, Integer, Float, DateTime
from backend.app.db.base import Base

class PortfolioState(Base):
    __tablename__ = "portfolio_state"

    id = Column(Integer, primary_key=True, index=True)
    total_capital = Column(Float)
    used_capital = Column(Float)
    open_positions = Column(Integer)
    updated_at = Column(DateTime)
