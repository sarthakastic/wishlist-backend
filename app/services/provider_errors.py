"""Turns provider failures into safe HTTP errors (no banking data, no provider internals)."""
import logging

from fastapi import HTTPException

from app.integrations.payout_provider import ProviderError

logger = logging.getLogger(__name__)

# Cashfree error codes -> message safe to show the user
FRIENDLY_MESSAGES = {
    "bank_account_number_invalid": "Bank account number is not valid",
    "bank_account_number_length_exceeded": "Bank account number is too long",
    "bank_account_number_length_short": "Bank account number is too short",
    "bank_ifsc_invalid": "IFSC code is not valid",
    "bank_ifsc_missing": "IFSC code is required",
    "bank_account_number_missing": "Bank account number is required",
    "bank_account_number_same_as_source": "This account cannot receive payouts",
    "beneficiary_account_same_as_source": "This account cannot receive payouts",
    "vba_beneficiary_not_allowed": "Virtual accounts cannot receive payouts",
    "vba_bene_not_allowed": "Virtual accounts cannot receive payouts",
}


def to_http_exception(error: ProviderError) -> HTTPException:
    if error.outcome_unknown:
        return HTTPException(
            status_code=504,
            detail="The payment provider did not respond. Please try again shortly"
        )
    if error.http_status is None:
        return HTTPException(
            status_code=503,
            detail="The payment provider is unreachable. Please try again shortly"
        )
    if error.code == "apis_not_enabled":
        logger.error("payout APIs are not enabled for this Cashfree account")
        return HTTPException(
            status_code=503,
            detail="Payouts are not enabled for this platform yet"
        )
    if error.http_status in (401, 403):
        logger.error("payout provider rejected our credentials (%s)", error.code)
        return HTTPException(
            status_code=503,
            detail="Payouts are temporarily unavailable"
        )
    if error.code in FRIENDLY_MESSAGES:
        return HTTPException(status_code=422, detail=FRIENDLY_MESSAGES[error.code])

    return HTTPException(
        status_code=422,
        detail=f"The payment provider rejected the request ({error.code or 'unknown'})"
    )


# Payment Gateway / Easy Split error codes -> message safe to show the user
GATEWAY_FRIENDLY_MESSAGES = {
    "bank_details_invalid": "Bank account number or IFSC is not valid",
    "kyc_details_missing": "Some KYC details are missing",
    "vendor_not_active": "The wisher's receiving account is not active yet",
    "splits_exceed_order_amount": "The contribution amount could not be split",
}


def gateway_http_exception(error: ProviderError) -> HTTPException:
    """Like to_http_exception, for the contributions payment gateway."""
    if error.outcome_unknown:
        return HTTPException(
            status_code=504,
            detail="The payment provider did not respond. Please try again shortly"
        )
    if error.http_status is None:
        return HTTPException(
            status_code=503,
            detail="The payment provider is unreachable. Please try again shortly"
        )
    if error.code == "easy_split_not_enabled":
        logger.error("Easy Split is not enabled for this Cashfree account")
        return HTTPException(
            status_code=503,
            detail="Contributions are not enabled for this platform yet"
        )
    if error.http_status in (401, 403):
        logger.error("payment gateway rejected our credentials (%s)", error.code)
        return HTTPException(
            status_code=503,
            detail="Contributions are temporarily unavailable"
        )

    code = error.code or ""
    if code in GATEWAY_FRIENDLY_MESSAGES:
        return HTTPException(status_code=422, detail=GATEWAY_FRIENDLY_MESSAGES[code])
    # Field errors look like "kyc_details.pan_invalid" or "bank.ifsc_invalid"
    if code.startswith("kyc_details.pan"):
        return HTTPException(status_code=422, detail="PAN is not valid")
    if code.startswith("bank.") or code.startswith("bank_"):
        return HTTPException(status_code=422, detail="Bank account number or IFSC is not valid")
    if code.startswith("upi."):
        return HTTPException(status_code=422, detail="UPI ID is not valid")
    if code.startswith("phone"):
        return HTTPException(status_code=422, detail="Phone number is not valid")

    return HTTPException(
        status_code=422,
        detail=f"The payment provider rejected the request ({code or 'unknown'})"
    )
