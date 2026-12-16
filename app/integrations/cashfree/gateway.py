"""Cashfree Payment Gateway + Easy Split, behind the PaymentGateway interface.

Contributors pay through a PG order whose order_splits send the wisher's share to their
Easy Split vendor account; Cashfree settles that share straight to the wisher's bank.
"""
import base64
import hashlib
import hmac
import json
import logging
from decimal import Decimal, InvalidOperation

from app.core.constants import ReceivingAccountStatus
from app.core.masking import redact
from app.integrations.cashfree.client import CashfreeClient
from app.integrations.payment_gateway import (
    OrderInput,
    ProviderOrder,
    ProviderPayment,
    ProviderPaymentEvent,
    ProviderVendor,
    VendorInput,
)
from app.integrations.payout_provider import ProviderError

logger = logging.getLogger(__name__)

PG_BASE_URLS = {
    "TEST": "https://sandbox.cashfree.com/pg",
    "PROD": "https://api.cashfree.com/pg",
}

# Easy Split insists on a business_type even for individuals, from its own category list
INDIVIDUAL_BUSINESS_TYPE = "Miscellaneous"

FAILED_VENDOR_STATUSES = {"BANK_VALIDATION_FAILED", "BLOCKED", "DELETED", "INACTIVE"}
PAYMENT_EVENT_TYPES = {
    "PAYMENT_SUCCESS_WEBHOOK",
    "PAYMENT_FAILED_WEBHOOK",
    "PAYMENT_USER_DROPPED_WEBHOOK",
}


def map_vendor_status(status: str | None) -> str:
    status = (status or "").upper()
    if status == "ACTIVE":
        return ReceivingAccountStatus.ACTIVE
    if status in FAILED_VENDOR_STATUSES or "FAILED" in status or "REJECT" in status:
        return ReceivingAccountStatus.FAILED
    # PENDING, IN_BANK_VALIDATION, IN_BENE_CREATION, anything new
    return ReceivingAccountStatus.PENDING


def _decimal(value) -> Decimal | None:
    try:
        return Decimal(str(value)) if value is not None else None
    except InvalidOperation:
        return None


def _str(value) -> str | None:
    return str(value) if value is not None else None


class CashfreePaymentGateway:
    name = "cashfree_pg"

    def __init__(self, client: CashfreeClient):
        self._client = client
        self.checkout_mode = "production" if client.environment == "PROD" else "sandbox"

    # --- Easy Split vendors -------------------------------------------------

    def create_vendor(self, data: VendorInput) -> ProviderVendor:
        payload = {
            "vendor_id": data.vendor_id,
            "status": "ACTIVE",
            "name": data.name,
            "email": data.email,
            "phone": data.phone,
            # ₹1 penny test on the bank account before the vendor turns ACTIVE
            "verify_account": True,
            "dashboard_access": False,
            # T+1 settlement at 11:00 AM
            "schedule_option": 1,
            "kyc_details": {
                "account_type": "INDIVIDUAL",
                "business_type": INDIVIDUAL_BUSINESS_TYPE,
                "pan": data.pan,
            },
        }
        if data.vpa:
            payload["upi"] = {"vpa": data.vpa, "account_holder": data.name}
        else:
            payload["bank"] = {
                "account_number": data.bank_account_number,
                "account_holder": data.name,
                "ifsc": data.bank_ifsc,
            }

        return self._to_vendor(self._client.request("POST", "/easy-split/vendors", json=payload))

    def get_vendor(self, vendor_id: str) -> ProviderVendor:
        try:
            body = self._client.request("GET", f"/easy-split/vendors/{vendor_id}")
        except ProviderError as error:
            # Cashfree answers 400 "vendor does not exist" rather than 404
            if error.http_status == 400 and "does not exist" in error.message.lower():
                raise ProviderError(
                    "Vendor not found", http_status=404, code="vendor_not_found"
                ) from error
            raise

        return self._to_vendor(body)

    def _to_vendor(self, body: dict) -> ProviderVendor:
        provider_status = _str(body.get("status"))
        return ProviderVendor(
            vendor_id=str(body.get("vendor_id") or ""),
            status=map_vendor_status(provider_status),
            provider_status=provider_status,
            raw=redact(body),
        )

    # --- Orders ---------------------------------------------------------------

    def create_order(self, data: OrderInput) -> ProviderOrder:
        order_meta = {"return_url": data.return_url}
        if data.notify_url:
            order_meta["notify_url"] = data.notify_url

        customer = {
            "customer_id": data.customer_id,
            "customer_phone": data.customer_phone,
            "customer_email": data.customer_email,
            "customer_name": data.customer_name,
        }

        payload = {
            "order_id": data.order_id,
            "order_amount": float(data.amount),
            "order_currency": "INR",
            "customer_details": {key: value for key, value in customer.items() if value},
            "order_meta": order_meta,
            "order_expiry_time": data.expires_at.isoformat(timespec="seconds"),
            "order_note": data.note,
            # Static split: the wisher's share goes to their vendor balance,
            # the rest (platform commission) stays with the merchant account
            "order_splits": [
                {"vendor_id": data.vendor_id, "amount": float(data.vendor_amount)}
            ],
        }
        if not data.note:
            payload.pop("order_note")

        return self._to_order(self._client.request("POST", "/orders", json=payload))

    def get_order(self, order_id: str) -> ProviderOrder:
        return self._to_order(self._client.request("GET", f"/orders/{order_id}"))

    def get_order_payments(self, order_id: str) -> list[ProviderPayment]:
        body = self._client.request("GET", f"/orders/{order_id}/payments")
        # The endpoint returns a bare JSON array, which the client wraps as {"data": [...]}
        items = body.get("data") if isinstance(body.get("data"), list) else []
        return [self._to_payment(order_id, item) for item in items if isinstance(item, dict)]

    def _to_order(self, body: dict) -> ProviderOrder:
        return ProviderOrder(
            order_id=str(body.get("order_id") or ""),
            cf_order_id=_str(body.get("cf_order_id")),
            order_status=str(body.get("order_status") or "").upper(),
            amount=_decimal(body.get("order_amount")),
            payment_session_id=body.get("payment_session_id"),
            raw=redact(body),
        )

    def _to_payment(self, order_id: str, data: dict) -> ProviderPayment:
        return ProviderPayment(
            order_id=order_id,
            cf_payment_id=_str(data.get("cf_payment_id")),
            payment_status=str(data.get("payment_status") or "").upper(),
            amount=_decimal(data.get("payment_amount")),
            payment_group=_str(data.get("payment_group")),
            bank_reference=_str(data.get("bank_reference")),
            message=_str(data.get("payment_message")),
        )

    # --- Webhooks -------------------------------------------------------------

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> bool:
        signature = headers.get("x-webhook-signature")
        timestamp = headers.get("x-webhook-timestamp")
        if not signature or not timestamp:
            return False

        # base64(HMAC-SHA256(secret_key, timestamp + raw_body))
        digest = hmac.new(
            self._client.client_secret.encode(),
            timestamp.encode() + raw_body,
            hashlib.sha256
        ).digest()
        expected = base64.b64encode(digest).decode()
        return hmac.compare_digest(expected, signature)

    def parse_webhook(self, raw_body: bytes) -> ProviderPaymentEvent:
        try:
            body = json.loads(raw_body)
        except ValueError as exc:
            raise ProviderError("Webhook body is not valid JSON") from exc
        if not isinstance(body, dict) or not body.get("type"):
            raise ProviderError("Webhook body has no event type")

        event_type = str(body["type"])
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        order = data.get("order") if isinstance(data.get("order"), dict) else {}
        payment = data.get("payment") if isinstance(data.get("payment"), dict) else None

        parsed_payment = None
        if event_type in PAYMENT_EVENT_TYPES and payment and order.get("order_id"):
            parsed_payment = self._to_payment(str(order["order_id"]), payment)

        return ProviderPaymentEvent(
            event_type=event_type,
            payment=parsed_payment,
            raw=redact(body),
        )

    def close(self) -> None:
        self._client.close()
