import uuid
from datetime import date, datetime, timezone
from sqlalchemy import (
    Column, Date, DateTime, Integer, Numeric,
    String, UniqueConstraint
)
from sqlalchemy.dialects.postgresql import UUID
from backend.app.db.base import Base
from backend.app.core.utils.market_phase import get_market_phase, get_session_date, get_execution_policy


class PaperTrade(Base):
    __tablename__ = "paper_trades"
    __table_args__ = (
        UniqueConstraint("intent_id", name="uq_paper_trades_intent_id"),
    )

    paper_trade_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    intent_id      = Column(UUID(as_uuid=True), nullable=False, index=True)
    decision_id    = Column(UUID(as_uuid=True), nullable=False, index=True)
    client_order_id = Column(String(64), nullable=True, unique=True)

    symbol         = Column(String(32), nullable=False)
    side           = Column(String(8),  nullable=False)     # BUY / SELL
    session_date   = Column(Date,       nullable=False,
                            default=get_session_date)       # IST trading date

    requested_qty  = Column(Integer,    nullable=False)
    filled_qty     = Column(Integer,    nullable=False)
    remaining_qty  = Column(Integer,    nullable=False)

    decision_price        = Column(Numeric(18, 6), nullable=False)
    simulated_fill_price  = Column(Numeric(18, 6), nullable=False)   # Source of truth
    simulated_slippage_bps = Column(Numeric(10, 4), nullable=False)
    latency_ms            = Column(Integer,         nullable=False)

    status         = Column(String(32), nullable=False)    # FILLED / PARTIAL / MISSED
    market_phase   = Column(String(16), nullable=False,
                            default=get_market_phase)       # OPEN/NORMAL/MIDDAY/CLOSE/AFTER
    execution_policy = Column(String(16), nullable=False,
                              default=lambda: get_execution_policy(get_market_phase())) # ACTIVE / OBSERVE_ONLY

    created_at     = Column(DateTime(timezone=True), nullable=False,
                            default=lambda: datetime.now(timezone.utc))
    filled_at      = Column(DateTime(timezone=True), nullable=True)
