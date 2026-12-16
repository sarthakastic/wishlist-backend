import json
from decimal import Decimal

import httpx
import pytest

from app.core.constants import BeneficiaryVerificationStatus, PayoutStatus
from app.core.masking import redact
from app.integrations.cashfree.mapping import map_beneficiary_status, map_transfer_status
from app.integrations.payout_provider import ProviderError, TransferInput
from tests.conftest import sign_webhook, transfer_body


@pytest.mark.parametrize("status, code, expected", [
    ("SUCCESS", "COMPLETED", PayoutStatus.SUCCESS),
    ("SUCCESS", "SENT_TO_BENEFICIARY", PayoutStatus.PENDING),
    ("SUCCESS", None, PayoutStatus.PENDING),
    ("RECEIVED", "RECEIVED", PayoutStatus.PENDING),
    ("QUEUED", "QUEUED", PayoutStatus.PENDING),
    ("PENDING", "SCHEDULED_FOR_NEXT_WORKINGDAY", PayoutStatus.PENDING),
    ("APPROVAL_PENDING", "RISK_CHECK_MANUAL_REVIEW_REQ", PayoutStatus.PENDING),
    ("FAILED", "INSUFFICIENT_BALANCE", PayoutStatus.FAILED),
    ("REJECTED", "BENE_NOT_EXIST", PayoutStatus.FAILED),
    ("MANUALLY_REJECTED", "MANUALLY_REJECTED", PayoutStatus.FAILED),
    ("REVERSED", "ACCOUNT_BLOCKED", PayoutStatus.REVERSED),
    ("SOMETHING_NEW", None, PayoutStatus.PENDING),
])
def test_transfer_status_mapping(status, code, expected):
    assert map_transfer_status(status, code) == expected


@pytest.mark.parametrize("status, expected", [
    ("VERIFIED", BeneficiaryVerificationStatus.VERIFIED),
    ("INITIATED", BeneficiaryVerificationStatus.PENDING),
    ("INVALID", BeneficiaryVerificationStatus.FAILED),
    ("FAILED", BeneficiaryVerificationStatus.FAILED),
    ("CANCELLED", BeneficiaryVerificationStatus.FAILED),
    ("DELETED", BeneficiaryVerificationStatus.REMOVED),
])
def test_beneficiary_status_mapping(status, expected):
    assert map_beneficiary_status(status) == expected


def test_redact_masks_banking_details():
    data = redact(transfer_body("t1", "SUCCESS", "COMPLETED"))
    instrument = data["beneficiary_details"]["beneficiary_instrument_details"]
    assert instrument["bank_account_number"] == "XXXXXXXXXXX1191"
    assert instrument["bank_ifsc"] == "YESB0000262"


def test_client_sends_documented_headers(cashfree):
    from app.api.deps import get_payout_provider
    from app.main import app

    route = cashfree.post("/transfers").respond(
        200, json=transfer_body("t1", "RECEIVED", "RECEIVED")
    )
    provider = app.dependency_overrides[get_payout_provider]()

    result = provider.initiate_transfer(TransferInput(
        transfer_id="t1", beneficiary_id="b1", amount=Decimal("10.50")
    ))

    request = route.calls.last.request
    assert request.headers["x-client-id"] == "test_client_id"
    assert request.headers["x-client-secret"] == "test_client_secret"
    assert request.headers["x-api-version"] == "2024-01-01"
    assert request.headers["x-request-id"]
    body = json.loads(request.content)
    assert body == {
        "transfer_id": "t1",
        "transfer_amount": 10.5,
        "transfer_currency": "INR",
        "beneficiary_details": {"beneficiary_id": "b1"},
    }
    assert result.status == PayoutStatus.PENDING
    assert result.provider_reference == "CF123456"


def test_client_error_classification(cashfree):
    from app.api.deps import get_payout_provider
    from app.main import app

    provider = app.dependency_overrides[get_payout_provider]()

    cashfree.get("/transfers").respond(
        404, json={"type": "invalid_request_error", "code": "transfer_id_not_found",
                   "message": "transfer_id does not exist"}
    )
    with pytest.raises(ProviderError) as not_found:
        provider.get_transfer("t1")
    assert not_found.value.is_not_found and not not_found.value.outcome_unknown

    cashfree.post("/transfers").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError) as timeout:
        provider.initiate_transfer(TransferInput("t2", "b1", Decimal("5")))
    assert timeout.value.outcome_unknown

    cashfree.get("/beneficiary").mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(ProviderError) as unreachable:
        provider.get_beneficiary("b1")
    assert not unreachable.value.outcome_unknown and unreachable.value.http_status is None

    cashfree.delete("/beneficiary").respond(500, json={"code": "internal_server_error"})
    with pytest.raises(ProviderError) as server_error:
        provider.remove_beneficiary("b1")
    assert server_error.value.outcome_unknown


def test_webhook_signature(cashfree):
    from app.api.deps import get_payout_provider
    from app.main import app

    provider = app.dependency_overrides[get_payout_provider]()
    raw, headers = sign_webhook({"type": "TRANSFER_SUCCESS", "data": {}})

    assert provider.verify_webhook(raw, headers)
    assert not provider.verify_webhook(raw + b" ", headers)
    assert not provider.verify_webhook(raw, {**headers, "x-webhook-timestamp": "1"})
    assert not provider.verify_webhook(raw, {})
