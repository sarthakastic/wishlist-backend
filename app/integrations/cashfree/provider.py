"""Cashfree Payouts V2 implementation of PayoutProvider.

Docs: https://www.cashfree.com/docs/api-reference/payouts/v2/payouts-api-v2-new
"""
import base64
import hashlib
import hmac
import json

from app.core.masking import redact
from app.integrations.cashfree.client import CashfreeClient
from app.integrations.cashfree.mapping import (
    map_beneficiary_status,
    map_transfer_status,
)
from app.integrations.payout_provider import (
    BeneficiaryInput,
    ProviderBeneficiary,
    ProviderError,
    ProviderTransfer,
    ProviderWebhookEvent,
    TransferInput,
)

TRANSFER_EVENT_PREFIX = "TRANSFER_"


class CashfreePayoutProvider:
    name = "cashfree"

    def __init__(self, client: CashfreeClient):
        self._client = client

    # Beneficiaries

    def create_beneficiary(self, data: BeneficiaryInput) -> ProviderBeneficiary:
        instrument = {}
        if data.bank_account_number:
            instrument["bank_account_number"] = data.bank_account_number
            instrument["bank_ifsc"] = data.bank_ifsc
        if data.vpa:
            instrument["vpa"] = data.vpa

        contact = {}
        if data.email:
            contact["beneficiary_email"] = data.email
        if data.phone:
            contact["beneficiary_phone"] = data.phone
            contact["beneficiary_country_code"] = data.country_code or "+91"

        payload = {
            "beneficiary_id": data.beneficiary_id,
            "beneficiary_name": data.name,
            "beneficiary_instrument_details": instrument,
        }
        if contact:
            payload["beneficiary_contact_details"] = contact

        body = self._client.request("POST", "/beneficiary", json=payload)
        return self._to_beneficiary(body)

    def get_beneficiary(self, beneficiary_id: str) -> ProviderBeneficiary:
        body = self._client.request(
            "GET", "/beneficiary", params={"beneficiary_id": beneficiary_id}
        )
        return self._to_beneficiary(body)

    def find_beneficiary_by_bank(
        self, bank_account_number: str, bank_ifsc: str
    ) -> ProviderBeneficiary:
        body = self._client.request(
            "GET",
            "/beneficiary",
            params={
                "bank_account_number": bank_account_number,
                "bank_ifsc": bank_ifsc,
            }
        )
        return self._to_beneficiary(body)

    def remove_beneficiary(self, beneficiary_id: str) -> ProviderBeneficiary:
        body = self._client.request(
            "DELETE", "/beneficiary", params={"beneficiary_id": beneficiary_id}
        )
        return self._to_beneficiary(body)

    @staticmethod
    def _to_beneficiary(body: dict) -> ProviderBeneficiary:
        status = body.get("beneficiary_status")
        return ProviderBeneficiary(
            beneficiary_id=body.get("beneficiary_id"),
            verification_status=map_beneficiary_status(status),
            provider_status=status,
            raw=redact(body)
        )

    # Transfers

    def initiate_transfer(self, data: TransferInput) -> ProviderTransfer:
        payload = {
            "transfer_id": data.transfer_id,
            # Cashfree takes a JSON number; amounts are already 2dp Decimals
            "transfer_amount": float(data.amount),
            "transfer_currency": data.currency,
            "beneficiary_details": {"beneficiary_id": data.beneficiary_id},
        }
        if data.mode:
            payload["transfer_mode"] = data.mode
        if data.remarks:
            payload["transfer_remarks"] = data.remarks

        body = self._client.request("POST", "/transfers", json=payload)
        return self._to_transfer(body, fallback_transfer_id=data.transfer_id)

    def get_transfer(self, transfer_id: str) -> ProviderTransfer:
        body = self._client.request(
            "GET", "/transfers", params={"transfer_id": transfer_id}
        )
        return self._to_transfer(body, fallback_transfer_id=transfer_id)

    @staticmethod
    def _to_transfer(body: dict, fallback_transfer_id: str | None = None) -> ProviderTransfer:
        status = body.get("status")
        status_code = body.get("status_code")
        return ProviderTransfer(
            transfer_id=body.get("transfer_id") or fallback_transfer_id,
            provider_reference=body.get("cf_transfer_id"),
            status=map_transfer_status(status, status_code),
            provider_status=status,
            provider_status_code=status_code,
            description=body.get("status_description"),
            utr=body.get("transfer_utr"),
            raw=redact(body)
        )

    # Webhooks (https://www.cashfree.com/docs/api-reference/payouts/v2/webhooks/webhooks-v2)

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> bool:
        signature = headers.get("x-webhook-signature")
        timestamp = headers.get("x-webhook-timestamp")
        if not signature or not timestamp:
            return False

        # base64(HMAC-SHA256(client_secret, timestamp + raw_body))
        digest = hmac.new(
            self._client.client_secret.encode(),
            timestamp.encode() + raw_body,
            hashlib.sha256
        ).digest()
        expected = base64.b64encode(digest).decode()
        return hmac.compare_digest(expected, signature)

    def parse_webhook(self, raw_body: bytes) -> ProviderWebhookEvent:
        try:
            body = json.loads(raw_body)
        except ValueError as exc:
            raise ProviderError("Webhook body is not valid JSON") from exc
        if not isinstance(body, dict) or not body.get("type"):
            raise ProviderError("Webhook body has no event type")

        event_type = str(body["type"])
        data = body.get("data") if isinstance(body.get("data"), dict) else {}

        transfer = None
        if event_type.startswith(TRANSFER_EVENT_PREFIX) and data.get("transfer_id"):
            transfer = self._to_transfer(data)

        return ProviderWebhookEvent(
            event_type=event_type,
            event_time=body.get("event_time"),
            transfer=transfer,
            raw=redact(body)
        )

    def close(self) -> None:
        self._client.close()
