import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from backend.app.db.base import Base
from backend.app.core.utils.market_phase import get_market_phase, get_execution_policy


class ValidationLog(Base):
    """
    Raw event-level validation output.
    Rolling windows are computed in the metrics layer — NOT persisted here.
    """
    __tablename__ = "validation_logs"

    validation_id        = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_trade_id       = Column(UUID(as_uuid=True), nullable=True,  index=True)
    decision_id          = Column(UUID(as_uuid=True), nullable=True,  index=True)

    symbol               = Column(String(32),      nullable=False)

    expected_price       = Column(Numeric(18, 6),  nullable=False)
    simulated_fill_price = Column(Numeric(18, 6),  nullable=False)

    drift_pct            = Column(Numeric(10, 6),  nullable=False)
    slippage_error_bps   = Column(Numeric(10, 4),  nullable=False)

    drift_tier           = Column(String(32),      nullable=False)   # NORMAL / CONFIDENCE_PENALTY / REDUCE_SIZE / HARD_FREEZE
    validator_action     = Column(String(64),      nullable=False)
    market_phase         = Column(String(16),      nullable=False,
                                  default=get_market_phase)           # OPEN/NORMAL/MIDDAY/CLOSE/AFTER
    execution_policy     = Column(String(16),      nullable=False,
                                  default=lambda: get_execution_policy(get_market_phase())) # ACTIVE / OBSERVE_ONLY

    created_at           = Column(DateTime(timezone=True), nullable=False,
                                  default=lambda: datetime.now(timezone.utc))
