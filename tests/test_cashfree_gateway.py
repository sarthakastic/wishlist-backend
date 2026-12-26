import httpx
import pytest

from app.api.deps import get_payment_gateway
from app.core.config import settings
from app.core.masking import redact
from app.integrations.cashfree import CashfreeClient, build_cashfree_gateway
from app.integrations.payment_gateway import ProviderError, VendorInput
from app.main import app
from app.models import WebhookEvent
from tests.conftest import sign_webhook

WEBHOOK_URL = "/webhooks/cashfree/pg"


@pytest.fixture
def gateway(cashfree_pg):
    return app.dependency_overrides[get_payment_gateway]()


def test_redact_masks_banking_details():
    data = redact({"bank": {"account_number": "026291800001191", "ifsc": "YESB0000262"}})
    assert data["bank"] == {"account_number": "XXXXXXXXXXX1191", "ifsc": "YESB0000262"}


def test_client_sends_documented_headers(cashfree_pg, gateway):
    route = cashfree_pg.get("/orders/o1").respond(200, json={"order_id": "o1"})

    gateway.get_order("o1")

    headers = route.calls.last.request.headers
    assert headers["x-client-id"] == "test_pg_app_id"
    assert headers["x-client-secret"] == "test_pg_secret"
    assert headers["x-api-version"] == "2026-01-01"
    assert headers["x-request-id"]


def test_client_error_classification(cashfree_pg, gateway):
    route = cashfree_pg.get("/orders/o1")

    def fail(**mock) -> ProviderError:
        route.mock(**mock)
        with pytest.raises(ProviderError) as raised:
            gateway.get_order("o1")
        return raised.value

    not_found = fail(return_value=httpx.Response(404, json={"code": "order_not_found"}))
    assert not_found.is_not_found and not not_found.outcome_unknown

    assert fail(side_effect=httpx.ReadTimeout("slow")).outcome_unknown

    unreachable = fail(side_effect=httpx.ConnectError("down"))
    assert not unreachable.outcome_unknown and unreachable.http_status is None

    route.side_effect = None
    assert fail(return_value=httpx.Response(500, json={"code": "api_error"})).outcome_unknown


def test_webhook_signature(gateway):
    raw, headers = sign_webhook({"type": "PAYMENT_SUCCESS_WEBHOOK", "data": {}})

    assert gateway.verify_webhook(raw, headers)
    assert not gateway.verify_webhook(raw + b" ", headers)
    assert not gateway.verify_webhook(raw, {**headers, "x-webhook-timestamp": "1"})
    assert not gateway.verify_webhook(raw, {})


def test_unhandled_unknown_and_malformed_webhooks(client, cashfree_pg, db):
    def send(body):
        raw, headers = sign_webhook(body)
        res = client.post(WEBHOOK_URL, content=raw, headers=headers)
        assert res.status_code == 200
        return res.json()["status"]

    assert send({"type": "REFUND_STATUS_WEBHOOK", "data": {}}) == "ignored"
    assert send({
        "type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": {"order": {"order_id": "not_ours"}, "payment": {"payment_status": "SUCCESS"}},
    }) == "ignored"
    assert send(b"not json") == "failed"
    assert db.query(WebhookEvent).filter_by(error="Unknown order").count() == 1


def test_reconcile_needs_an_admin(client, cashfree_pg, make_user):
    _, headers = make_user("someone@wisho.test")
    assert client.post("/admin/contributions/reconcile", headers=headers).status_code == 403
    assert client.post("/admin/contributions/reconcile").status_code == 401


def test_rejections_log_cashfrees_message_masked(cashfree_pg, gateway, caplog):
    cashfree_pg.get("/orders/o1").respond(400, json={
        "code": "api_request_failed", "type": "invalid_request_error",
        "message": "vendor ABCDE1234F with phone 9876543210 and a@b.in is invalid"
    })

    with caplog.at_level("WARNING"), pytest.raises(ProviderError):
        gateway.get_order("o1")

    line = caplog.text
    assert "code=api_request_failed" in line and "type=invalid_request_error" in line
    assert "is invalid" in line
    for secret in ("ABCDE1234F", "9876543210", "a@b.in"):
        assert secret not in line


def test_vendor_schedule_comes_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "CASHFREE_ENV", "TEST")
    monkeypatch.setattr(settings, "CASHFREE_PG_TEST_APP_ID", "test_pg_app_id")
    monkeypatch.setattr(settings, "CASHFREE_PG_TEST_SECRET_KEY", "test_pg_secret")
    monkeypatch.setattr(settings, "CASHFREE_VENDOR_SCHEDULE_ID", 11)
    sent = {}

    # Capture the request instead of sending it
    def capture(self, method, path, **kwargs):
        sent.update(kwargs["json"])
        return {"vendor_id": "v1", "status": "IN_BANK_VALIDATION"}

    monkeypatch.setattr(CashfreeClient, "request", capture)

    gateway = build_cashfree_gateway()
    gateway.create_vendor(VendorInput(
        vendor_id="v1", name="Asha Rao", email="asha@wisho.test", phone="9876543210",
        pan="ABCPV1234D", vpa="asha@ybl"
    ))
    gateway.close()

    assert sent["schedule_option"] == 11
