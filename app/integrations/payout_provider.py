"""Provider-neutral payout interface.

Services depend only on these types. Provider modules (app/integrations/cashfree)
translate their own payloads and statuses into them, so a second provider can be
added without touching business logic.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class BeneficiaryInput:
    beneficiary_id: str
    name: str
    bank_account_number: str | None = None
    bank_ifsc: str | None = None
    vpa: str | None = None
    email: str | None = None
    phone: str | None = None
    country_code: str | None = None


@dataclass(frozen=True)
class ProviderBeneficiary:
    beneficiary_id: str
    # One of BeneficiaryVerificationStatus
    verification_status: str
    provider_status: str | None
    raw: dict = field(default_factory=dict)  # already redacted


@dataclass(frozen=True)
class TransferInput:
    transfer_id: str
    beneficiary_id: str
    amount: Decimal
    currency: str = "INR"
    mode: str | None = None
    remarks: str | None = None


@dataclass(frozen=True)
class ProviderTransfer:
    transfer_id: str
    provider_reference: str | None
    # One of PayoutStatus
    status: str
    provider_status: str | None
    provider_status_code: str | None
    description: str | None = None
    utr: str | None = None
    raw: dict = field(default_factory=dict)  # already redacted


@dataclass(frozen=True)
class ProviderWebhookEvent:
    event_type: str
    event_time: str | None
    transfer: ProviderTransfer | None
    raw: dict = field(default_factory=dict)  # already redacted


class ProviderError(Exception):
    """A provider call failed.

    outcome_unknown is True when the request may have been processed anyway
    (timeouts after sending, 5xx). Callers must check status before retrying.
    """

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        code: str | None = None,
        outcome_unknown: bool = False
    ):
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.code = code
        self.outcome_unknown = outcome_unknown

    @property
    def is_not_found(self) -> bool:
        return self.http_status == 404


class ProviderNotConfigured(Exception):
    pass


class PayoutProvider(Protocol):
    name: str

    def create_beneficiary(self, data: BeneficiaryInput) -> ProviderBeneficiary: ...

    def get_beneficiary(self, beneficiary_id: str) -> ProviderBeneficiary: ...

    def find_beneficiary_by_bank(
        self, bank_account_number: str, bank_ifsc: str
    ) -> ProviderBeneficiary: ...

    def remove_beneficiary(self, beneficiary_id: str) -> ProviderBeneficiary: ...

    def initiate_transfer(self, data: TransferInput) -> ProviderTransfer: ...

    def get_transfer(self, transfer_id: str) -> ProviderTransfer: ...

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> bool: ...

    def parse_webhook(self, raw_body: bytes) -> ProviderWebhookEvent: ...

    def close(self) -> None: ...
