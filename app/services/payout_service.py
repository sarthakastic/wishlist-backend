import logging
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import AllocationLineStatus, PayoutStatus
from app.integrations.payout_provider import (
    PayoutProvider,
    ProviderError,
    ProviderTransfer,
    TransferInput,
)
from app.models import (
    PaymentAllocationLine,
    PayoutBeneficiary,
    PayoutStatusHistory,
    PayoutTransaction,
    User,
)
from app.services import beneficiary_service
from app.services.provider_errors import to_http_exception

logger = logging.getLogger(__name__)

MIN_PAYOUT_AMOUNT = Decimal("1.00")
# A lost transfer that the provider still doesn't know after this long was never received
NOT_FOUND_GRACE = timedelta(minutes=30)
UNCONFIRMED_REASON = "Provider did not confirm the transfer; reconcile before retrying"

# Statuses only move forward; late or duplicate updates can't undo a final state
ALLOWED_TRANSITIONS = {
    PayoutStatus.INITIATED: {
        PayoutStatus.PENDING,
        PayoutStatus.SUCCESS,
        PayoutStatus.FAILED,
        PayoutStatus.REVERSED,
    },
    PayoutStatus.PENDING: {
        PayoutStatus.PENDING,
        PayoutStatus.SUCCESS,
        PayoutStatus.FAILED,
        PayoutStatus.REVERSED,
    },
    PayoutStatus.SUCCESS: {PayoutStatus.SUCCESS, PayoutStatus.REVERSED},
    PayoutStatus.FAILED: {PayoutStatus.FAILED},
    PayoutStatus.REVERSED: {PayoutStatus.REVERSED},
}

LINE_STATUS_FOR_PAYOUT = {
    PayoutStatus.INITIATED: AllocationLineStatus.IN_PROGRESS,
    PayoutStatus.PENDING: AllocationLineStatus.IN_PROGRESS,
    PayoutStatus.SUCCESS: AllocationLineStatus.PAID,
    PayoutStatus.FAILED: AllocationLineStatus.FAILED,
    PayoutStatus.REVERSED: AllocationLineStatus.FAILED,
}


def serialize_payout(payout: PayoutTransaction, for_admin: bool = True) -> dict:
    beneficiary = payout.beneficiary
    data = {
        "id": payout.internal_transaction_id,
        "status": payout.status,
        "amount": payout.amount,
        "currency": payout.currency,
        "transfer_mode": payout.transfer_mode,
        "utr": payout.utr,
        "failure_reason": payout.failure_reason,
        "beneficiary": {
            "id": beneficiary.id,
            "name": beneficiary.beneficiary_name,
            "instrument_type": beneficiary.instrument_type,
            "bank_account_number": (
                f"XXXXXX{beneficiary.account_last4}"
                if beneficiary.account_last4 else None
            ),
            "bank_ifsc": beneficiary.bank_ifsc,
            "vpa": beneficiary.vpa_masked
        },
        "created_at": payout.created_at,
        "updated_at": payout.updated_at
    }

    if for_admin:
        data.update({
            "provider": payout.provider,
            "provider_transfer_id": payout.provider_transfer_id,
            "provider_reference": payout.provider_reference,
            "provider_status": payout.provider_status,
            "provider_status_code": payout.provider_status_code,
            "needs_reconciliation": payout.needs_reconciliation,
            "attempt": payout.attempt,
            "allocation_line_id": payout.allocation_line_id,
            "recipient_user_id": beneficiary.user_id,
            "initiated_by_user_id": payout.initiated_by_user_id
        })

    return data


def new_transfer_id(line_id: int, attempt: int) -> str:
    # Cashfree: max 40 chars, alphanumeric and underscore. The random part keeps ids
    # unique even if the database is reset (the provider remembers old ids)
    return f"wsh_l{line_id}_a{attempt}_{secrets.token_hex(6)}"


def get_payout(internal_transaction_id: str, db: Session) -> PayoutTransaction:
    payout = db.query(PayoutTransaction).filter(
        PayoutTransaction.internal_transaction_id == internal_transaction_id
    ).first()

    if not payout:
        raise HTTPException(
            status_code=404,
            detail="Payout not found"
        )

    return payout


def list_payouts(
    db: Session,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0
) -> tuple[int, list[PayoutTransaction]]:
    query = db.query(PayoutTransaction)
    if status:
        query = query.filter(PayoutTransaction.status == status)

    total = query.count()
    payouts = query.order_by(PayoutTransaction.id.desc()).offset(offset).limit(limit).all()
    return total, payouts


def list_user_payouts(
    user: User,
    db: Session,
    limit: int = 50,
    offset: int = 0
) -> tuple[int, list[PayoutTransaction]]:
    query = db.query(PayoutTransaction).join(PayoutBeneficiary).filter(
        PayoutBeneficiary.user_id == user.id
    )

    total = query.count()
    payouts = query.order_by(PayoutTransaction.id.desc()).offset(offset).limit(limit).all()
    return total, payouts


def _record_status(
    payout: PayoutTransaction,
    new_status: str,
    source: str,
    db: Session
):
    if payout.status == new_status:
        return

    db.add(PayoutStatusHistory(
        payout_id=payout.id,
        from_status=payout.status,
        to_status=new_status,
        provider_status=payout.provider_status,
        provider_status_code=payout.provider_status_code,
        source=source
    ))
    payout.status = new_status

    if payout.allocation_line is not None:
        payout.allocation_line.payout_status = LINE_STATUS_FOR_PAYOUT[new_status]


def apply_provider_transfer(
    payout: PayoutTransaction,
    transfer: ProviderTransfer,
    source: str,
    db: Session
) -> bool:
    """Applies a provider status update. Returns False if it was stale and ignored."""
    if transfer.provider_reference and not payout.provider_reference:
        payout.provider_reference = transfer.provider_reference

    if transfer.status not in ALLOWED_TRANSITIONS[payout.status]:
        logger.info(
            "ignoring %s update %s -> %s for payout %s",
            source, payout.status, transfer.status, payout.internal_transaction_id
        )
        return False

    payout.provider_status = transfer.provider_status
    payout.provider_status_code = transfer.provider_status_code
    payout.provider_response = transfer.raw
    payout.needs_reconciliation = False
    if transfer.utr:
        payout.utr = transfer.utr

    if transfer.status in (PayoutStatus.FAILED, PayoutStatus.REVERSED):
        payout.failure_reason = (
            transfer.provider_status_code or transfer.provider_status or "failed"
        )
    else:
        payout.failure_reason = None

    _record_status(payout, transfer.status, source, db)
    return True


def _validate_amount(amount: Decimal):
    if amount < MIN_PAYOUT_AMOUNT:
        raise HTTPException(
            status_code=422,
            detail=f"Payout amount must be at least {MIN_PAYOUT_AMOUNT}"
        )
    if amount > settings.PAYOUT_MAX_AMOUNT:
        raise HTTPException(
            status_code=422,
            detail=f"Payout amount exceeds the limit of {settings.PAYOUT_MAX_AMOUNT}"
        )


def initiate_payout(
    allocation_line_id: int,
    transfer_mode: str | None,
    remarks: str | None,
    admin: User,
    db: Session,
    provider: PayoutProvider
) -> PayoutTransaction:
    # Row lock serialises concurrent requests for the same line
    line = db.query(PaymentAllocationLine).filter(
        PaymentAllocationLine.id == allocation_line_id
    ).with_for_update().first()

    if not line:
        raise HTTPException(
            status_code=404,
            detail="Allocation line not found"
        )

    active = db.query(PayoutTransaction).filter(
        PayoutTransaction.allocation_line_id == line.id,
        PayoutTransaction.status.in_(PayoutStatus.IN_FLIGHT + (PayoutStatus.SUCCESS,))
    ).first()
    if active or line.payout_status == AllocationLineStatus.PAID:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A payout for this allocation line already exists"
        )

    beneficiary = beneficiary_service.get_active_beneficiary(line.recipient_user_id, db)
    if not beneficiary or not beneficiary_service.is_payout_eligible(beneficiary):
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Recipient has no verified payout account"
        )

    _validate_amount(line.amount)

    last_attempt = db.query(func.max(PayoutTransaction.attempt)).filter(
        PayoutTransaction.allocation_line_id == line.id
    ).scalar() or 0
    attempt = last_attempt + 1

    payout = PayoutTransaction(
        internal_transaction_id=str(uuid.uuid4()),
        provider=provider.name,
        provider_transfer_id=new_transfer_id(line.id, attempt),
        beneficiary_id=beneficiary.id,
        allocation_line_id=line.id,
        attempt=attempt,
        amount=line.amount,
        currency="INR",
        transfer_mode=transfer_mode,
        status=PayoutStatus.INITIATED,
        initiated_by_user_id=admin.id
    )
    db.add(payout)
    db.flush()
    db.add(PayoutStatusHistory(
        payout_id=payout.id,
        from_status=None,
        to_status=PayoutStatus.INITIATED,
        source="api"
    ))
    line.payout_status = AllocationLineStatus.IN_PROGRESS

    # The record exists before any money moves, so every transfer is traceable
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A payout for this allocation line already exists"
        )
    db.refresh(payout)

    _send_transfer(payout, remarks, db, provider)
    return payout


def _send_transfer(
    payout: PayoutTransaction,
    remarks: str | None,
    db: Session,
    provider: PayoutProvider
):
    request = TransferInput(
        transfer_id=payout.provider_transfer_id,
        beneficiary_id=payout.beneficiary.provider_beneficiary_id,
        amount=payout.amount,
        currency=payout.currency,
        mode=payout.transfer_mode,
        remarks=remarks
    )

    try:
        transfer = provider.initiate_transfer(request)

    except ProviderError as error:
        if error.outcome_unknown:
            # Might have gone through. Never assume failure; reconcile by transfer_id
            payout.needs_reconciliation = True
            payout.failure_reason = UNCONFIRMED_REASON
            _record_status(payout, PayoutStatus.PENDING, "api", db)
        else:
            # Definitive rejection, or never sent at all: safe to mark failed
            payout.failure_reason = error.code or "provider_unreachable"
            _record_status(payout, PayoutStatus.FAILED, "api", db)

        db.commit()
        db.refresh(payout)
        return

    apply_provider_transfer(payout, transfer, "api", db)
    db.commit()
    db.refresh(payout)


def refresh_payout(
    payout: PayoutTransaction,
    db: Session,
    provider: PayoutProvider
) -> PayoutTransaction:
    try:
        transfer = provider.get_transfer(payout.provider_transfer_id)

    except ProviderError as error:
        if error.is_not_found and payout.status in PayoutStatus.IN_FLIGHT:
            _handle_not_found(payout, db)
            return payout
        raise to_http_exception(error)

    apply_provider_transfer(payout, transfer, "poll", db)
    db.commit()
    db.refresh(payout)
    return payout


def _handle_not_found(payout: PayoutTransaction, db: Session):
    # created_at is stored in the DB session's local time, so compare against the DB clock
    now = db.execute(text("SELECT LOCALTIMESTAMP")).scalar()

    if payout.needs_reconciliation and now - payout.created_at > NOT_FOUND_GRACE:
        payout.needs_reconciliation = False
        payout.failure_reason = "transfer_not_found_at_provider"
        _record_status(payout, PayoutStatus.FAILED, "poll", db)
        db.commit()

    db.refresh(payout)


def retry_payout(
    payout: PayoutTransaction,
    transfer_mode: str | None,
    admin: User,
    db: Session,
    provider: PayoutProvider
) -> PayoutTransaction:
    if payout.status in PayoutStatus.IN_FLIGHT:
        # Ask the provider first; an uncertain transfer is never retried blindly
        refresh_payout(payout, db, provider)

    if payout.status in PayoutStatus.IN_FLIGHT:
        raise HTTPException(
            status_code=409,
            detail="The payout outcome is not final yet, so it cannot be retried"
        )
    if payout.status not in PayoutStatus.RETRYABLE:
        raise HTTPException(
            status_code=409,
            detail="Only failed or reversed payouts can be retried"
        )

    latest = db.query(func.max(PayoutTransaction.attempt)).filter(
        PayoutTransaction.allocation_line_id == payout.allocation_line_id
    ).scalar()
    if payout.attempt != latest:
        raise HTTPException(
            status_code=409,
            detail="A newer attempt exists for this payout"
        )

    return initiate_payout(
        payout.allocation_line_id,
        transfer_mode or payout.transfer_mode,
        None,
        admin,
        db,
        provider
    )


def reconcile_pending(
    db: Session,
    provider: PayoutProvider,
    limit: int = 50
) -> dict:
    payouts = db.query(PayoutTransaction).filter(
        PayoutTransaction.status.in_(PayoutStatus.IN_FLIGHT)
    ).order_by(PayoutTransaction.updated_at).limit(limit).all()

    summary = {"checked": 0, "updated": 0, "errors": 0}
    for payout in payouts:
        before = payout.status
        try:
            refresh_payout(payout, db, provider)
        except HTTPException:
            db.rollback()
            summary["errors"] += 1
            continue

        summary["checked"] += 1
        if payout.status != before:
            summary["updated"] += 1

    return summary
