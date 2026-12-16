import hashlib
import logging

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.core.constants import WebhookProcessingStatus
from app.integrations.payment_gateway import PaymentGateway, ProviderError
from app.models import Contribution, WebhookEvent
from app.services import contribution_service

logger = logging.getLogger(__name__)


def handle_payment_webhook(
    raw_body: bytes,
    headers: dict[str, str],
    db: Session,
    gateway: PaymentGateway
) -> dict:
    """Payment Gateway webhooks (contributions): verify, dedupe, apply."""
    # Nothing in the payload is trusted until the signature checks out
    if not gateway.verify_webhook(raw_body, headers):
        logger.warning("rejected %s webhook with invalid signature", gateway.name)
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature"
        )

    # Providers send no event id; identical bodies are the same delivery
    dedupe_key = hashlib.sha256(raw_body).hexdigest()
    if db.query(WebhookEvent.id).filter(WebhookEvent.dedupe_key == dedupe_key).first():
        return {"status": "duplicate"}

    event = WebhookEvent(provider=gateway.name, dedupe_key=dedupe_key)

    try:
        parsed = gateway.parse_webhook(raw_body)
    except ProviderError as error:
        # Verified but unreadable: keep a record, and still answer 200 so the
        # provider doesn't disable the webhook over one bad delivery
        event.processing_status = WebhookProcessingStatus.FAILED
        event.error = error.message
        return _save(event, db)

    event.event_type = parsed.event_type
    event.payload = parsed.raw

    # Refund and settlement events are stored but not acted on yet
    if parsed.payment is None:
        event.processing_status = WebhookProcessingStatus.IGNORED
        return _save(event, db)

    # provider_transfer_id holds the provider's reference: here, the order id
    event.provider_transfer_id = parsed.payment.order_id
    contribution = db.query(Contribution).filter(
        Contribution.order_id == parsed.payment.order_id
    ).with_for_update().first()

    if not contribution:
        event.processing_status = WebhookProcessingStatus.IGNORED
        event.error = "Unknown order"
        return _save(event, db)

    applied = contribution_service.apply_payment(contribution, parsed.payment, db)
    event.processing_status = WebhookProcessingStatus.PROCESSED
    if not applied:
        event.error = (
            f"Not applied; contribution is {contribution.status}"
            + (" (needs reconciliation)" if contribution.needs_reconciliation else "")
        )

    return _save(event, db)


def _save(event: WebhookEvent, db: Session) -> dict:
    event.processed_at = func.now()
    db.add(event)

    try:
        db.commit()
    except IntegrityError:
        # The same delivery was processed concurrently
        db.rollback()
        return {"status": "duplicate"}

    return {"status": event.processing_status}
