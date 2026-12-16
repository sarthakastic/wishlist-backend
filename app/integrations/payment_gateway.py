"""Provider-neutral interface for collecting contributions (payment gateway + marketplace split).

Services depend only on these types. app/integrations/cashfree/gateway.py translates
Cashfree's Payment Gateway and Easy Split payloads into them.
"""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class VendorInput:
    vendor_id: str
    name: str
    email: str
    phone: str
    pan: str
    bank_account_number: str | None = None
    bank_ifsc: str | None = None
    vpa: str | None = None


@dataclass(frozen=True)
class ProviderVendor:
    vendor_id: str
    # One of ReceivingAccountStatus
    status: str
    provider_status: str | None
    raw: dict = field(default_factory=dict)  # already redacted


@dataclass(frozen=True)
class OrderInput:
    order_id: str
    amount: Decimal
    # The recipient's share, settled by the provider straight to their vendor account
    vendor_id: str
    vendor_amount: Decimal
    customer_id: str
    customer_phone: str
    customer_email: str | None
    customer_name: str | None
    return_url: str
    notify_url: str | None
    expires_at: datetime
    note: str | None = None


@dataclass(frozen=True)
class ProviderOrder:
    order_id: str
    cf_order_id: str | None
    # Provider order status, e.g. ACTIVE, PAID, EXPIRED, TERMINATED
    order_status: str
    amount: Decimal | None
    payment_session_id: str | None = None
    raw: dict = field(default_factory=dict)  # already redacted


@dataclass(frozen=True)
class ProviderPayment:
    order_id: str
    cf_payment_id: str | None
    # SUCCESS, FAILED, PENDING, USER_DROPPED, ...
    payment_status: str
    amount: Decimal | None
    payment_group: str | None = None
    bank_reference: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class ProviderPaymentEvent:
    event_type: str
    payment: ProviderPayment | None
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


class PaymentGateway(Protocol):
    name: str
    # "sandbox" or "production", passed to the browser checkout SDK
    checkout_mode: str

    def create_vendor(self, data: VendorInput) -> ProviderVendor: ...

    def get_vendor(self, vendor_id: str) -> ProviderVendor: ...

    def create_order(self, data: OrderInput) -> ProviderOrder: ...

    def get_order(self, order_id: str) -> ProviderOrder: ...

    def get_order_payments(self, order_id: str) -> list[ProviderPayment]: ...

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> bool: ...

    def parse_webhook(self, raw_body: bytes) -> ProviderPaymentEvent: ...

    def close(self) -> None: ...
