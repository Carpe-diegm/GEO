import uuid
from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from backend.app.db.base import Base
from backend.app.core.utils.market_phase import get_market_phase


class ExecutionAnomaly(Base):
    __tablename__ = "execution_anomalies"

    anomaly_id     = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_trade_id = Column(UUID(as_uuid=True), nullable=True,  index=True)

    symbol         = Column(String(32),  nullable=True)
    anomaly_type   = Column(String(64),  nullable=False)   # ZOMBIE_ORDER / STALE_DATA / etc.
    severity       = Column(String(16),  nullable=False)   # LOW / HIGH / CRITICAL

    # If blocking=True this anomaly prevents promotion.
    # Not every anomaly should freeze promotion (e.g. latency spikes vs zombie orders).
    blocking       = Column(Boolean,     nullable=False, default=True)
    resolved       = Column(Boolean,     nullable=False, default=False)
    market_phase   = Column(String(16),  nullable=False,
                            default=get_market_phase)    # OPEN/NORMAL/MIDDAY/CLOSE/AFTER

    metadata_json  = Column(JSONB,       nullable=True)

    created_at     = Column(DateTime(timezone=True), nullable=False,
                            default=lambda: datetime.now(timezone.utc))
    resolved_at    = Column(DateTime(timezone=True), nullable=True)
