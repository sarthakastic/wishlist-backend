from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.db.base import Base


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(30), nullable=False)
    # Providers send no event id, so the SHA-256 of the raw body identifies a delivery
    dedupe_key = Column(String(64), unique=True, nullable=False)
    event_type = Column(String(60))
    # The provider's reference for the event; for contributions, the order id
    provider_transfer_id = Column(String(40), index=True)
    payload = Column(JSONB)
    processing_status = Column(String(20), nullable=False)
    error = Column(Text)
    received_at = Column(DateTime, server_default=func.now(), nullable=False)
    processed_at = Column(DateTime)
