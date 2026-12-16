"""Cashfree status values -> internal statuses. Kept here so nothing else knows Cashfree's vocabulary."""
import logging

from app.core.constants import BeneficiaryVerificationStatus, PayoutStatus

logger = logging.getLogger(__name__)

BENEFICIARY_STATUS_MAP = {
    "VERIFIED": BeneficiaryVerificationStatus.VERIFIED,
    "INITIATED": BeneficiaryVerificationStatus.PENDING,
    "INVALID": BeneficiaryVerificationStatus.FAILED,
    "FAILED": BeneficiaryVerificationStatus.FAILED,
    "CANCELLED": BeneficiaryVerificationStatus.FAILED,
    "DELETED": BeneficiaryVerificationStatus.REMOVED,
}

PENDING_TRANSFER_STATUSES = {
    "RECEIVED",
    "QUEUED",
    "PENDING",
    "APPROVAL_PENDING",
    "APPOVAL_PENDING",  # spelling used in one place of Cashfree's docs
    "VALIDATION_PENDING",
}
FAILED_TRANSFER_STATUSES = {"FAILED", "REJECTED", "MANUALLY_REJECTED"}


def map_beneficiary_status(status: str | None) -> str:
    mapped = BENEFICIARY_STATUS_MAP.get((status or "").upper())
    if mapped is None:
        logger.warning("unknown cashfree beneficiary_status %r", status)
        return BeneficiaryVerificationStatus.PENDING
    return mapped


def map_transfer_status(status: str | None, status_code: str | None) -> str:
    status = (status or "").upper()
    status_code = (status_code or "").upper()

    if status == "SUCCESS":
        # SENT_TO_BENEFICIARY is still waiting for the beneficiary bank to credit
        return PayoutStatus.SUCCESS if status_code == "COMPLETED" else PayoutStatus.PENDING
    if status in PENDING_TRANSFER_STATUSES:
        return PayoutStatus.PENDING
    if status in FAILED_TRANSFER_STATUSES:
        return PayoutStatus.FAILED
    if status == "REVERSED":
        return PayoutStatus.REVERSED

    logger.warning("unknown cashfree transfer status %r/%r", status, status_code)
    return PayoutStatus.PENDING
