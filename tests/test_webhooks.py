import json

import httpx
import pytest

from app.models import WebhookEvent
from tests.conftest import sign_webhook, transfer_body
from tests.payout_helpers import allocate, onboard, sent_transfer_id

URL = "/webhooks/cashfree/payouts"


@pytest.fixture
def pending_payout(client, cashfree, admin, make_user):
    _, admin_headers = admin
    recipient, headers = make_user("asha@wisho.test")
    onboard(client, cashfree, headers)
    line_id = allocate(client, admin_headers, recipient.id)
    route = cashfree.post("/transfers").mock(
        side_effect=lambda request: httpx.Response(
            200, json=transfer_body(json.loads(request.content)["transfer_id"], "RECEIVED", "RECEIVED")
        )
    )
    payout = client.post("/admin/payouts", headers=admin_headers,
                         json={"allocation_line_id": line_id}).json()["payout"]
    return {"payout": payout, "transfer_id": sent_transfer_id(route), "admin": admin_headers}


def event(event_type, transfer_id, status, code, **extra):
    return {
        "type": event_type,
        "event_time": "2026-11-26T10:00:00",
        "data": transfer_body(transfer_id, status, code, **extra),
    }


def payout_status(client, pending_payout):
    return client.get(f"/admin/payouts/{pending_payout['payout']['id']}",
                      headers=pending_payout["admin"]).json()


def test_valid_success_event(client, pending_payout, db):
    raw, headers = sign_webhook(event(
        "TRANSFER_SUCCESS", pending_payout["transfer_id"], "SUCCESS", "COMPLETED", transfer_utr="UTR9"
    ))

    res = client.post(URL, content=raw, headers=headers)

    assert res.status_code == 200 and res.json() == {"status": "processed"}
    payout = payout_status(client, pending_payout)
    assert payout["status"] == "SUCCESS" and payout["utr"] == "UTR9"
    stored = db.query(WebhookEvent).one()
    assert "026291800001191" not in json.dumps(stored.payload)


def test_invalid_signature_rejected(client, pending_payout, db):
    raw, headers = sign_webhook(event(
        "TRANSFER_SUCCESS", pending_payout["transfer_id"], "SUCCESS", "COMPLETED"
    ))
    tampered = raw.replace(b"COMPLETED", b"COMPLETED ")

    assert client.post(URL, content=tampered, headers=headers).status_code == 401
    assert client.post(URL, content=raw, headers={"content-type": "application/json"}).status_code == 401
    assert payout_status(client, pending_payout)["status"] == "PENDING"
    assert db.query(WebhookEvent).count() == 0


def test_duplicate_delivery_processed_once(client, pending_payout, db):
    raw, headers = sign_webhook(event(
        "TRANSFER_SUCCESS", pending_payout["transfer_id"], "SUCCESS", "COMPLETED"
    ))

    assert client.post(URL, content=raw, headers=headers).json() == {"status": "processed"}
    assert client.post(URL, content=raw, headers=headers).json() == {"status": "duplicate"}
    assert db.query(WebhookEvent).count() == 1


def test_unknown_transfer_acknowledged_and_ignored(client, pending_payout, db):
    raw, headers = sign_webhook(event("TRANSFER_SUCCESS", "not_ours", "SUCCESS", "COMPLETED"))

    res = client.post(URL, content=raw, headers=headers)

    assert res.status_code == 200 and res.json() == {"status": "ignored"}
    assert db.query(WebhookEvent).one().error == "Unknown transfer"


def test_failed_event(client, pending_payout):
    raw, headers = sign_webhook(event(
        "TRANSFER_FAILED", pending_payout["transfer_id"], "FAILED", "INVALID_ACCOUNT_FAIL"
    ))

    client.post(URL, content=raw, headers=headers)

    payout = payout_status(client, pending_payout)
    assert payout["status"] == "FAILED" and payout["failure_reason"] == "INVALID_ACCOUNT_FAIL"


def test_late_pending_event_cannot_undo_success(client, pending_payout):
    transfer_id = pending_payout["transfer_id"]
    for body in (
        event("TRANSFER_SUCCESS", transfer_id, "SUCCESS", "COMPLETED"),
        event("TRANSFER_ACKNOWLEDGED", transfer_id, "PENDING", "SENT_TO_BANK"),
    ):
        raw, headers = sign_webhook(body)
        client.post(URL, content=raw, headers=headers)

    assert payout_status(client, pending_payout)["status"] == "SUCCESS"

    raw, headers = sign_webhook(event("TRANSFER_REVERSED", transfer_id, "REVERSED", "ACCOUNT_BLOCKED"))
    client.post(URL, content=raw, headers=headers)
    assert payout_status(client, pending_payout)["status"] == "REVERSED"


def test_non_transfer_and_malformed_events(client, pending_payout, db):
    raw, headers = sign_webhook({"type": "LOW_BALANCE_ALERT", "data": {"balance": 10}})
    assert client.post(URL, content=raw, headers=headers).json() == {"status": "ignored"}

    raw, headers = sign_webhook(b"not json")
    assert client.post(URL, content=raw, headers=headers).json() == {"status": "failed"}
