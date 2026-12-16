import hashlib
import hmac
import logging
import secrets

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import (
    BeneficiaryVerificationStatus,
    InstrumentType,
    PayoutStatus,
)
from app.core.masking import mask_vpa
from app.integrations.payout_provider import (
    BeneficiaryInput,
    PayoutProvider,
    ProviderBeneficiary,
    ProviderError,
)
from app.models import PayoutBeneficiary, PayoutTransaction, User
from app.schemas import BeneficiaryCreate
from app.services.provider_errors import to_http_exception

logger = logging.getLogger(__name__)

AWAITING_PROVIDER = "Awaiting confirmation from the payment provider"


def serialize_beneficiary(beneficiary: PayoutBeneficiary) -> dict:
    return {
        "id": beneficiary.id,
        "beneficiary_id": beneficiary.provider_beneficiary_id,
        "user_id": beneficiary.user_id,
        "name": beneficiary.beneficiary_name,
        "instrument_type": beneficiary.instrument_type,
        "bank_account_number": (
            f"XXXXXX{beneficiary.account_last4}" if beneficiary.account_last4 else None
        ),
        "bank_ifsc": beneficiary.bank_ifsc,
        "vpa": beneficiary.vpa_masked,
        "verification_status": beneficiary.verification_status,
        "provider_status": beneficiary.provider_status,
        "payout_eligible": is_payout_eligible(beneficiary),
        "failure_reason": beneficiary.failure_reason,
        "is_active": beneficiary.is_active,
        "created_at": beneficiary.created_at,
        "updated_at": beneficiary.updated_at
    }


def is_payout_eligible(beneficiary: PayoutBeneficiary) -> bool:
    return (
        beneficiary.is_active
        and beneficiary.verification_status == BeneficiaryVerificationStatus.VERIFIED
    )


# Keyed hash so the same account can be detected without storing the number
def instrument_fingerprint(data: BeneficiaryCreate) -> str:
    if data.vpa:
        value = f"upi:{data.vpa}"
    else:
        value = f"bank:{data.bank_ifsc}:{data.bank_account_number}"

    key = hashlib.sha256(f"payout-fingerprint:{settings.SECRET_KEY}".encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def new_beneficiary_id(user_id: int) -> str:
    # Cashfree: max 50 chars, letters, numbers, underscore, pipe, dot
    return f"wsh_u{user_id}_{secrets.token_hex(8)}"


def get_active_beneficiary(user_id: int, db: Session) -> PayoutBeneficiary | None:
    return db.query(PayoutBeneficiary).filter(
        PayoutBeneficiary.user_id == user_id,
        PayoutBeneficiary.is_active.is_(True)
    ).first()


def get_my_beneficiary(user: User, db: Session) -> PayoutBeneficiary:
    beneficiary = get_active_beneficiary(user.id, db)

    if not beneficiary:
        raise HTTPException(
            status_code=404,
            detail="No payout account found"
        )

    return beneficiary


def get_beneficiary_by_id(beneficiary_id: int, db: Session) -> PayoutBeneficiary:
    beneficiary = db.query(PayoutBeneficiary).filter(
        PayoutBeneficiary.id == beneficiary_id
    ).first()

    if not beneficiary:
        raise HTTPException(
            status_code=404,
            detail="Payout account not found"
        )

    return beneficiary


def apply_provider_beneficiary(
    beneficiary: PayoutBeneficiary,
    result: ProviderBeneficiary
):
    beneficiary.provider_status = result.provider_status
    beneficiary.verification_status = result.verification_status
    beneficiary.failure_reason = None

    if result.verification_status == BeneficiaryVerificationStatus.REMOVED:
        beneficiary.is_active = False


def _deactivate(beneficiary: PayoutBeneficiary, status: str, reason: str | None):
    beneficiary.is_active = False
    beneficiary.verification_status = status
    beneficiary.failure_reason = reason


def has_payouts_in_flight(beneficiary: PayoutBeneficiary, db: Session) -> bool:
    return db.query(PayoutTransaction).filter(
        PayoutTransaction.beneficiary_id == beneficiary.id,
        PayoutTransaction.status.in_(PayoutStatus.IN_FLIGHT)
    ).first() is not None


def _ensure_fingerprint_free(fingerprint: str, user: User, db: Session):
    taken = db.query(PayoutBeneficiary).filter(
        PayoutBeneficiary.instrument_fingerprint == fingerprint,
        PayoutBeneficiary.is_active.is_(True),
        PayoutBeneficiary.user_id != user.id
    ).first()

    if taken:
        raise HTTPException(
            status_code=409,
            detail="This bank account or UPI ID is already linked to another account"
        )


def create_beneficiary(
    user: User,
    data: BeneficiaryCreate,
    db: Session,
    provider: PayoutProvider
) -> PayoutBeneficiary:
    fingerprint = instrument_fingerprint(data)
    existing = get_active_beneficiary(user.id, db)

    if existing and existing.provider_status is None:
        # An earlier attempt never got an answer; settle it before starting over
        existing = _resolve_unconfirmed(existing, db, provider)

    if existing:
        if existing.instrument_fingerprint == fingerprint:
            # Repeated request with the same details: return what we have
            return existing

        raise HTTPException(
            status_code=409,
            detail="You already have a payout account. Replace it instead of adding another"
        )

    _ensure_fingerprint_free(fingerprint, user, db)

    beneficiary = PayoutBeneficiary(
        user_id=user.id,
        provider=provider.name,
        provider_beneficiary_id=new_beneficiary_id(user.id),
        beneficiary_name=data.name,
        instrument_type=InstrumentType.UPI if data.vpa else InstrumentType.BANK,
        account_last4=data.bank_account_number[-4:] if data.bank_account_number else None,
        bank_ifsc=data.bank_ifsc,
        vpa_masked=mask_vpa(data.vpa),
        instrument_fingerprint=fingerprint,
        verification_status=BeneficiaryVerificationStatus.PENDING,
        failure_reason=AWAITING_PROVIDER,
        is_active=True
    )

    # Saved before calling the provider so a retry reuses the same beneficiary_id
    db.add(beneficiary)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This payout account is already registered"
        )
    db.refresh(beneficiary)

    _register_with_provider(beneficiary, data, user, db, provider)
    return beneficiary


def _register_with_provider(
    beneficiary: PayoutBeneficiary,
    data: BeneficiaryCreate,
    user: User,
    db: Session,
    provider: PayoutProvider
):
    request = BeneficiaryInput(
        beneficiary_id=beneficiary.provider_beneficiary_id,
        name=data.name,
        bank_account_number=data.bank_account_number,
        bank_ifsc=data.bank_ifsc,
        vpa=data.vpa,
        email=user.email,
        phone=data.phone,
        country_code="+91" if data.phone else None
    )

    try:
        try:
            result = provider.create_beneficiary(request)

        except ProviderError as error:
            if error.code == "beneficiary_id_already_exists":
                # Our own id: an earlier request did reach the provider
                result = provider.get_beneficiary(beneficiary.provider_beneficiary_id)
            elif error.code == "beneficiary_already_exists" and data.bank_account_number:
                result = _adopt_existing_bank_beneficiary(beneficiary, data, db, provider)
            else:
                raise

    except ProviderError as error:
        if error.outcome_unknown:
            # Keep the row pending; refresh or a repeated request will settle it
            db.commit()
            return

        _deactivate(
            beneficiary,
            BeneficiaryVerificationStatus.FAILED,
            error.code or "provider_error"
        )
        db.commit()
        raise to_http_exception(error)

    apply_provider_beneficiary(beneficiary, result)
    db.commit()
    db.refresh(beneficiary)


def _adopt_existing_bank_beneficiary(
    beneficiary: PayoutBeneficiary,
    data: BeneficiaryCreate,
    db: Session,
    provider: PayoutProvider
) -> ProviderBeneficiary:
    """The account is already registered with the provider under another id (e.g.
    created before a local record was lost). Reuse it if nobody here owns it."""
    result = provider.find_beneficiary_by_bank(data.bank_account_number, data.bank_ifsc)

    owned = db.query(PayoutBeneficiary).filter(
        PayoutBeneficiary.provider_beneficiary_id == result.beneficiary_id
    ).first()

    if owned or result.verification_status == BeneficiaryVerificationStatus.REMOVED:
        raise ProviderError(
            "Account already registered",
            http_status=409,
            code="beneficiary_already_exists"
        )

    beneficiary.provider_beneficiary_id = result.beneficiary_id
    return result


def _resolve_unconfirmed(
    beneficiary: PayoutBeneficiary,
    db: Session,
    provider: PayoutProvider
) -> PayoutBeneficiary | None:
    try:
        result = provider.get_beneficiary(beneficiary.provider_beneficiary_id)

    except ProviderError as error:
        if error.is_not_found:
            # Never created at the provider: release the slot
            _deactivate(
                beneficiary,
                BeneficiaryVerificationStatus.FAILED,
                "not_created_at_provider"
            )
            db.commit()
            return None
        raise to_http_exception(error)

    apply_provider_beneficiary(beneficiary, result)
    db.commit()
    db.refresh(beneficiary)
    return beneficiary if beneficiary.is_active else None


def refresh_beneficiary(
    beneficiary: PayoutBeneficiary,
    db: Session,
    provider: PayoutProvider
) -> PayoutBeneficiary:
    if beneficiary.provider_status is None:
        _resolve_unconfirmed(beneficiary, db, provider)
        db.refresh(beneficiary)
        return beneficiary

    try:
        result = provider.get_beneficiary(beneficiary.provider_beneficiary_id)

    except ProviderError as error:
        if error.is_not_found:
            _deactivate(
                beneficiary,
                BeneficiaryVerificationStatus.REMOVED,
                "not_found_at_provider"
            )
            db.commit()
            db.refresh(beneficiary)
            return beneficiary
        raise to_http_exception(error)

    apply_provider_beneficiary(beneficiary, result)
    db.commit()
    db.refresh(beneficiary)
    return beneficiary


def remove_beneficiary(
    beneficiary: PayoutBeneficiary,
    db: Session,
    provider: PayoutProvider
) -> PayoutBeneficiary:
    if has_payouts_in_flight(beneficiary, db):
        raise HTTPException(
            status_code=409,
            detail="A payout to this account is still in progress"
        )

    try:
        provider.remove_beneficiary(beneficiary.provider_beneficiary_id)

    except ProviderError as error:
        # Already gone at the provider is fine; anything else keeps the local record
        if not error.is_not_found:
            raise to_http_exception(error)

    _deactivate(beneficiary, BeneficiaryVerificationStatus.REMOVED, None)
    beneficiary.provider_status = "DELETED"
    db.commit()
    db.refresh(beneficiary)
    return beneficiary


# There is no update API in Payouts V2, so new details = remove + create
def replace_beneficiary(
    user: User,
    data: BeneficiaryCreate,
    db: Session,
    provider: PayoutProvider
) -> PayoutBeneficiary:
    current = get_my_beneficiary(user, db)
    fingerprint = instrument_fingerprint(data)

    if current.instrument_fingerprint == fingerprint:
        raise HTTPException(
            status_code=409,
            detail="These are already your payout details"
        )

    # Fail before removing anything if the new details can't be used
    _ensure_fingerprint_free(fingerprint, user, db)

    remove_beneficiary(current, db, provider)
    return create_beneficiary(user, data, db, provider)
