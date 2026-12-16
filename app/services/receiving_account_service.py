"""Wisher onboarding for contributions: one Easy Split vendor per wisher."""
import logging
import secrets

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.core.constants import InstrumentType, ReceivingAccountStatus
from app.core.masking import mask_vpa
from app.integrations.payment_gateway import PaymentGateway, ProviderVendor, VendorInput
from app.integrations.payout_provider import ProviderError
from app.models import ReceivingAccount, User
from app.schemas import ReceivingAccountCreate
from app.services.provider_errors import gateway_http_exception

logger = logging.getLogger(__name__)

AWAITING_PROVIDER = "Awaiting confirmation from the payment provider"
STATUS_REASONS = {
    "BANK_VALIDATION_FAILED": "Cashfree could not verify this bank account. Check the details and submit again",
    "BLOCKED": "Cashfree has blocked this account. Contact support",
    "DELETED": "This account was removed at Cashfree. Submit your details again",
}


def serialize_receiving_account(account: ReceivingAccount) -> dict:
    return {
        "id": account.id,
        "status": account.status,
        "provider_status": account.provider_status,
        "status_reason": account.status_reason,
        "can_receive": account.status == ReceivingAccountStatus.ACTIVE,
        "account_holder": account.account_holder,
        "instrument_type": account.instrument_type,
        "bank_account_number": (
            f"XXXXXX{account.account_last4}" if account.account_last4 else None
        ),
        "bank_ifsc": account.bank_ifsc,
        "vpa": account.vpa_masked,
        "pan": f"XXXXXX{account.pan_last4}",
        "created_at": account.created_at,
        "updated_at": account.updated_at
    }


def new_vendor_id(user_id: int) -> str:
    # Easy Split vendor ids allow letters, digits and underscores
    return f"wshv_u{user_id}_{secrets.token_hex(6)}"


def get_active_account(user_id: int, db: Session) -> ReceivingAccount | None:
    return db.query(ReceivingAccount).filter(
        ReceivingAccount.user_id == user_id,
        ReceivingAccount.is_active.is_(True)
    ).first()


def get_my_account(user: User, db: Session) -> ReceivingAccount:
    account = get_active_account(user.id, db)

    if not account:
        raise HTTPException(
            status_code=404,
            detail="You haven't set up a receiving account yet"
        )

    return account


def apply_provider_vendor(account: ReceivingAccount, result: ProviderVendor):
    account.provider_status = result.provider_status
    account.status = result.status
    account.status_reason = (
        STATUS_REASONS.get(result.provider_status or "",
                           "Cashfree could not verify these details")
        if result.status == ReceivingAccountStatus.FAILED else None
    )


def _deactivate(account: ReceivingAccount, status: str, reason: str | None):
    account.is_active = False
    account.status = status
    account.status_reason = reason
    account.removed_at = func.now()


def create_receiving_account(
    user: User,
    data: ReceivingAccountCreate,
    db: Session,
    gateway: PaymentGateway
) -> ReceivingAccount:
    current = get_active_account(user.id, db)
    if current and current.status != ReceivingAccountStatus.FAILED:
        raise HTTPException(
            status_code=409,
            detail="You already have a receiving account. Replace it instead"
        )
    if current:
        # A rejected account is simply superseded by the new submission
        _deactivate(current, current.status, current.status_reason)
        db.flush()

    account = ReceivingAccount(
        user_id=user.id,
        provider=gateway.name,
        vendor_id=new_vendor_id(user.id),
        account_holder=data.account_holder,
        instrument_type=InstrumentType.UPI if data.vpa else InstrumentType.BANK,
        account_last4=data.bank_account_number[-4:] if data.bank_account_number else None,
        bank_ifsc=data.bank_ifsc,
        vpa_masked=mask_vpa(data.vpa),
        pan_last4=data.pan[-4:],
        status=ReceivingAccountStatus.PENDING,
        status_reason=AWAITING_PROVIDER
    )
    # Saved before calling the provider, so a lost response can be reconciled
    db.add(account)
    db.commit()
    db.refresh(account)

    try:
        result = gateway.create_vendor(VendorInput(
            vendor_id=account.vendor_id,
            name=data.account_holder,
            email=user.email,
            phone=data.phone,
            pan=data.pan,
            bank_account_number=data.bank_account_number,
            bank_ifsc=data.bank_ifsc,
            vpa=data.vpa
        ))

    except ProviderError as error:
        if error.outcome_unknown:
            # The vendor may exist; /refresh asks the provider later
            logger.warning("vendor %s creation outcome unknown", account.vendor_id)
            return account

        _deactivate(account, ReceivingAccountStatus.FAILED, error.code or "rejected")
        db.commit()
        raise gateway_http_exception(error)

    apply_provider_vendor(account, result)
    db.commit()
    db.refresh(account)
    return account


def refresh_receiving_account(
    account: ReceivingAccount,
    db: Session,
    gateway: PaymentGateway
) -> ReceivingAccount:
    try:
        result = gateway.get_vendor(account.vendor_id)

    except ProviderError as error:
        if error.is_not_found:
            # Never created (lost request) or removed at the provider
            account.status = ReceivingAccountStatus.FAILED
            account.status_reason = (
                "Setup did not complete. Submit your details again"
                if account.provider_status is None
                else STATUS_REASONS["DELETED"]
            )
            db.commit()
            db.refresh(account)
            return account
        raise gateway_http_exception(error)

    apply_provider_vendor(account, result)
    db.commit()
    db.refresh(account)
    return account


# Easy Split recommends a new vendor (not an update) when bank details change, so
# settlements already in flight to the old vendor are not delayed
def replace_receiving_account(
    user: User,
    data: ReceivingAccountCreate,
    db: Session,
    gateway: PaymentGateway
) -> ReceivingAccount:
    current = get_my_account(user, db)
    _deactivate(current, current.status, "Replaced")
    db.commit()

    return create_receiving_account(user, data, db, gateway)


# Stops new contributions. Already-paid shares still settle to the old vendor account.
def remove_receiving_account(account: ReceivingAccount, db: Session) -> ReceivingAccount:
    _deactivate(account, account.status, "Removed")
    db.commit()
    db.refresh(account)
    return account
