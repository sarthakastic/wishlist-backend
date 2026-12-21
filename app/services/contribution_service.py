"""Contributions: a contributor pays towards a wish through a payment-gateway order.

The order's split sends the wisher's share to their Easy Split vendor account, so the
platform never holds or forwards the wisher's money. A contribution only becomes PAID
on a signed webhook or on the backend's own order lookup, never on the browser's word.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.core.config import settings
from app.core.constants import (
    ContributionStatus,
    ItemStatus,
    ReceivingAccountStatus,
    WorkspaceRole,
)
from app.integrations.payment_gateway import (
    OrderInput,
    PaymentGateway,
    ProviderError,
    ProviderOrder,
    ProviderPayment,
)
from app.models import Contribution, Item, User
from app.schemas import ContributionCreate
from app.services import item_service, receiving_account_service, workspace_service
from app.services.provider_errors import gateway_http_exception

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
READ_ROLES = [WorkspaceRole.OWNER, WorkspaceRole.EDITOR, WorkspaceRole.VIEWER]

# Provider order status -> contribution status (ACTIVE keeps it CREATED)
ORDER_STATUS_MAP = {
    "PAID": ContributionStatus.PAID,
    "EXPIRED": ContributionStatus.EXPIRED,
    "TERMINATED": ContributionStatus.FAILED,
}


def split_amount(amount: Decimal) -> tuple[Decimal, Decimal]:
    """Returns (commission, recipient share). Gateway fees are charged to Wisho, not the wisher."""
    commission = (amount * settings.CONTRIBUTION_COMMISSION_PERCENT / 100).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    return commission, amount - commission


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_open(contribution: Contribution) -> bool:
    return (
        contribution.status == ContributionStatus.CREATED
        and contribution.order_expires_at > _now()
    )


# --- Serialization --------------------------------------------------------------

def serialize_contribution(contribution: Contribution, viewer: User, db: Session) -> dict:
    is_contributor = viewer.id == contribution.contributor_id
    is_recipient = viewer.id == contribution.recipient_id

    contributor = None
    if is_contributor or not contribution.is_anonymous:
        person = db.get(User, contribution.contributor_id)
        contributor = {
            "id": person.id,
            "name": person.name,
            "profile_picture": person.profile_picture
        }

    data = {
        "id": contribution.id,
        "item_id": contribution.item_id,
        "workspace_id": contribution.workspace_id,
        "item_name": contribution.item_name,
        "amount": contribution.amount,
        "currency": contribution.currency,
        "message": contribution.message,
        "is_anonymous": contribution.is_anonymous,
        "contributor": contributor,
        "status": contribution.status,
        "paid_at": contribution.paid_at,
        "created_at": contribution.created_at,
        "is_mine": is_contributor
    }

    if is_contributor or is_recipient:
        data["failure_reason"] = contribution.failure_reason
        data["payment_method"] = contribution.payment_group
    if is_recipient:
        data["recipient_amount"] = contribution.recipient_amount
        data["commission_amount"] = contribution.commission_amount

    return data


def checkout_details(contribution: Contribution, gateway: PaymentGateway) -> dict | None:
    """What the browser SDK needs to (re)open checkout; None once it can't be paid."""
    if not _is_open(contribution) or not contribution.payment_session_id:
        return None

    return {
        "payment_session_id": contribution.payment_session_id,
        "order_id": contribution.order_id,
        "mode": gateway.checkout_mode,
        "expires_at": contribution.order_expires_at
    }


# --- Funding totals ---------------------------------------------------------------

def funding_by_item(item_ids: list[int], db: Session) -> dict[int, dict]:
    """Raised (paid) and held (checkout in progress) amounts per item."""
    totals = {item_id: {"raised": Decimal("0"), "held": Decimal("0"), "count": 0}
              for item_id in item_ids}
    if not item_ids:
        return totals

    paid = db.query(
        Contribution.item_id,
        sa_func.coalesce(sa_func.sum(Contribution.amount), 0),
        sa_func.count(Contribution.id)
    ).filter(
        Contribution.item_id.in_(item_ids),
        Contribution.status == ContributionStatus.PAID
    ).group_by(Contribution.item_id).all()

    held = db.query(
        Contribution.item_id,
        sa_func.coalesce(sa_func.sum(Contribution.amount), 0)
    ).filter(
        Contribution.item_id.in_(item_ids),
        Contribution.status == ContributionStatus.CREATED,
        Contribution.order_expires_at > _now()
    ).group_by(Contribution.item_id).all()

    for item_id, total, count in paid:
        totals[item_id]["raised"] = Decimal(total)
        totals[item_id]["count"] = count
    for item_id, total in held:
        totals[item_id]["held"] = Decimal(total)

    return totals


def _remaining(item: Item, funding: dict) -> Decimal:
    return max(Decimal(item.amount) - funding["raised"] - funding["held"], Decimal("0"))


def workspace_contributions(
    workspace_id: int,
    viewer: User,
    db: Session
) -> dict:
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id, viewer, db, allowed_roles=READ_ROLES, allow_public_view=True
    )

    items = db.query(Item).filter(Item.workspace_id == workspace_id).order_by(Item.id).all()
    funding = funding_by_item([item.id for item in items], db)

    account = receiving_account_service.get_active_account(workspace.owner_id, db)
    paid = db.query(Contribution).filter(
        Contribution.workspace_id == workspace_id,
        Contribution.status == ContributionStatus.PAID
    ).order_by(Contribution.paid_at.desc(), Contribution.id.desc()).all()

    return {
        "workspace_id": workspace_id,
        "receiving_enabled": bool(
            account and account.status == ReceivingAccountStatus.ACTIVE
        ),
        "commission_percent": settings.CONTRIBUTION_COMMISSION_PERCENT,
        "items": [
            {
                "item_id": item.id,
                "target": item.amount,
                "raised": funding[item.id]["raised"],
                "remaining": _remaining(item, funding[item.id]),
                "contribution_count": funding[item.id]["count"],
                "reserved": item_service.reservation_active(item)
            }
            for item in items
        ],
        "contributions": [serialize_contribution(c, viewer, db) for c in paid]
    }


# --- Creating a contribution ---------------------------------------------------

def create_contribution(
    user: User,
    data: ContributionCreate,
    db: Session,
    gateway: PaymentGateway
) -> Contribution:
    # Row lock: concurrent checkouts on one wish can't both claim the remaining amount
    item = db.query(Item).filter(Item.id == data.item_id).with_for_update().first()
    if not item:
        raise HTTPException(status_code=404, detail="Wish not found")

    workspace, _ = workspace_service.check_workspace_permission(
        item.workspace_id, user, db, allowed_roles=READ_ROLES, allow_public_view=True
    )

    if workspace.owner_id == user.id:
        raise HTTPException(status_code=400, detail="You can't contribute to your own wish")
    if item.status != ItemStatus.PENDING:
        raise HTTPException(status_code=409, detail="This wish is already fulfilled")
    if item_service.reservation_active(item):
        raise HTTPException(
            status_code=409,
            detail="Someone is gifting this wish in person, so it can't take contributions"
        )
    if data.amount > settings.CONTRIBUTION_MAX_AMOUNT:
        raise HTTPException(
            status_code=422,
            detail=f"A single contribution can be at most ₹{settings.CONTRIBUTION_MAX_AMOUNT}"
        )

    account = receiving_account_service.get_active_account(workspace.owner_id, db)
    if not account or account.status != ReceivingAccountStatus.ACTIVE:
        raise HTTPException(
            status_code=409,
            detail="The wisher hasn't set up receiving contributions yet"
        )

    remaining = _remaining(item, funding_by_item([item.id], db)[item.id])
    if remaining <= 0:
        raise HTTPException(
            status_code=409,
            detail="This wish is fully funded or has payments in progress"
        )
    if data.amount > remaining:
        raise HTTPException(
            status_code=422,
            detail=f"You can contribute at most ₹{remaining} to this wish"
        )

    commission, recipient_amount = split_amount(data.amount)
    contribution = Contribution(
        item_id=item.id,
        workspace_id=workspace.id,
        item_name=item.name,
        contributor_id=user.id,
        recipient_id=workspace.owner_id,
        receiving_account_id=account.id,
        vendor_id=account.vendor_id,
        amount=data.amount,
        commission_amount=commission,
        recipient_amount=recipient_amount,
        message=data.message,
        is_anonymous=data.is_anonymous,
        provider=gateway.name,
        order_id=f"wsh_c_{secrets.token_hex(10)}",
        order_expires_at=_now() + timedelta(minutes=settings.CONTRIBUTION_ORDER_TTL_MINUTES),
        status=ContributionStatus.CREATED
    )
    # Saved (and the item lock released) before calling the provider
    db.add(contribution)
    db.commit()
    db.refresh(contribution)

    notify_url = None
    if settings.BACKEND_PUBLIC_URL and settings.BACKEND_PUBLIC_URL.startswith("https://"):
        notify_url = f"{settings.BACKEND_PUBLIC_URL.rstrip('/')}/webhooks/cashfree/pg"

    try:
        order = gateway.create_order(OrderInput(
            order_id=contribution.order_id,
            amount=contribution.amount,
            vendor_id=contribution.vendor_id,
            vendor_amount=contribution.recipient_amount,
            customer_id=f"wsh_u{user.id}",
            customer_phone=data.phone,
            customer_email=user.email,
            customer_name=user.name,
            # Cashfree appends ?order_id=...; the page re-checks status with the backend
            return_url=f"{settings.FRONTEND_URL.rstrip('/')}/contributions/{contribution.id}",
            notify_url=notify_url,
            expires_at=contribution.order_expires_at,
            note=f"Wisho contribution {contribution.id}"
        ))

    except ProviderError as error:
        if error.outcome_unknown:
            # The order may exist; sync_contribution resolves it from the provider
            contribution.needs_reconciliation = True
        else:
            contribution.status = ContributionStatus.FAILED
            contribution.failure_reason = error.code or "order_rejected"
        db.commit()
        raise gateway_http_exception(error)

    contribution.cf_order_id = order.cf_order_id
    contribution.payment_session_id = order.payment_session_id
    contribution.provider_response = order.raw
    db.commit()
    db.refresh(contribution)
    return contribution


# --- Status updates -------------------------------------------------------------

def _mark_item_funded_if_complete(contribution: Contribution, db: Session):
    if contribution.item_id is None:
        return

    item = db.query(Item).filter(Item.id == contribution.item_id).with_for_update().first()
    if not item or item.status != ItemStatus.PENDING:
        return

    raised = funding_by_item([item.id], db)[item.id]["raised"]
    if raised >= Decimal(item.amount):
        item.status = ItemStatus.FINISHED


def mark_paid(
    contribution: Contribution,
    payment: ProviderPayment | None,
    db: Session
) -> bool:
    """Returns False when the update is ignored (already paid, or the amount is wrong)."""
    if contribution.status == ContributionStatus.PAID:
        return False

    if payment and payment.amount is not None and payment.amount != contribution.amount:
        # Never fulfil on a mismatched amount; leave it for a human to look at
        logger.error(
            "contribution %s paid amount mismatch (expected %s, got %s)",
            contribution.id, contribution.amount, payment.amount
        )
        contribution.needs_reconciliation = True
        contribution.failure_reason = "amount_mismatch"
        return False

    # PAID can follow EXPIRED/FAILED: a late payment still settles to the wisher
    contribution.status = ContributionStatus.PAID
    contribution.paid_at = func.now()
    contribution.failure_reason = None
    contribution.needs_reconciliation = False
    if payment:
        contribution.cf_payment_id = payment.cf_payment_id
        contribution.payment_group = payment.payment_group
        contribution.bank_reference = payment.bank_reference

    db.flush()
    _mark_item_funded_if_complete(contribution, db)
    return True


def apply_payment(
    contribution: Contribution,
    payment: ProviderPayment,
    db: Session
) -> bool:
    if payment.payment_status == "SUCCESS":
        return mark_paid(contribution, payment, db)

    if contribution.status == ContributionStatus.CREATED and payment.payment_status in (
        "FAILED", "USER_DROPPED", "CANCELLED", "VOID"
    ):
        # The order stays payable until it expires, so the contributor can retry
        contribution.failure_reason = payment.message or payment.payment_status.lower()
        return True

    return False


def apply_order(contribution: Contribution, order: ProviderOrder, db: Session, gateway: PaymentGateway):
    contribution.provider_response = order.raw
    if order.cf_order_id:
        contribution.cf_order_id = order.cf_order_id
    contribution.needs_reconciliation = False

    if order.amount is not None and order.amount != contribution.amount:
        logger.error("contribution %s order amount mismatch", contribution.id)
        contribution.needs_reconciliation = True
        return

    status = ORDER_STATUS_MAP.get(order.order_status)
    if status == ContributionStatus.PAID:
        payments = gateway.get_order_payments(contribution.order_id)
        success = next((p for p in payments if p.payment_status == "SUCCESS"), None)
        mark_paid(contribution, success, db)
    elif status and contribution.status == ContributionStatus.CREATED:
        contribution.status = status


def sync_contribution(
    contribution: Contribution,
    db: Session,
    gateway: PaymentGateway
) -> Contribution:
    """Asks the provider for the order's real status. Only touches unpaid contributions."""
    if contribution.status == ContributionStatus.PAID:
        return contribution

    try:
        order = gateway.get_order(contribution.order_id)
        apply_order(contribution, order, db, gateway)

    except ProviderError as error:
        if error.is_not_found:
            # Order creation never reached the provider
            contribution.status = ContributionStatus.FAILED
            contribution.failure_reason = "order_not_created"
            contribution.needs_reconciliation = False
        else:
            logger.warning(
                "could not sync contribution %s (%s)", contribution.id, error.code
            )
            db.rollback()
            return contribution

    db.commit()
    db.refresh(contribution)
    return contribution


# --- Reading ----------------------------------------------------------------------

def get_contribution_for(contribution_id: int, user: User, db: Session) -> Contribution:
    contribution = db.get(Contribution, contribution_id)

    # Same 404 for "not yours" so ids can't be probed
    if not contribution or user.id not in (
        contribution.contributor_id, contribution.recipient_id
    ):
        raise HTTPException(status_code=404, detail="Contribution not found")

    return contribution


def list_my_contributions(user: User, db: Session) -> list[Contribution]:
    return db.query(Contribution).filter(
        Contribution.contributor_id == user.id
    ).order_by(Contribution.id.desc()).all()


def list_received_contributions(user: User, db: Session) -> list[Contribution]:
    return db.query(Contribution).filter(
        Contribution.recipient_id == user.id,
        Contribution.status == ContributionStatus.PAID
    ).order_by(Contribution.paid_at.desc(), Contribution.id.desc()).all()


def reconcile_open(db: Session, gateway: PaymentGateway, limit: int = 100) -> dict:
    """Syncs unpaid contributions that are still open or need reconciliation."""
    pending = db.query(Contribution).filter(
        (Contribution.status == ContributionStatus.CREATED)
        | Contribution.needs_reconciliation.is_(True)
    ).order_by(Contribution.id).limit(limit).all()

    changed = 0
    for contribution in pending:
        before = contribution.status
        sync_contribution(contribution, db, gateway)
        changed += contribution.status != before

    return {"checked": len(pending), "changed": changed}
