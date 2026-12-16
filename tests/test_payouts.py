import json

import httpx
import pytest
from sqlalchemy import text

from app.models import PaymentAllocationLine, PayoutStatusHistory, PayoutTransaction
from tests.conftest import transfer_body
from tests.payout_helpers import allocate, onboard, sent_transfer_id


@pytest.fixture
def ready(client, cashfree, admin, make_user):
    """A verified recipient and an unpaid allocation line of 1000."""
    _, admin_headers = admin
    recipient, recipient_headers = make_user("asha@wisho.test")
    onboard(client, cashfree, recipient_headers)
    line_id = allocate(client, admin_headers, recipient.id)
    return {"admin": admin_headers, "recipient": recipient_headers, "line_id": line_id}


def accept_transfer(cashfree, status="RECEIVED", code="RECEIVED"):
    return cashfree.post("/transfers").mock(
        side_effect=lambda request: httpx.Response(
            200, json=transfer_body(json.loads(request.content)["transfer_id"], status, code)
        )
    )


def test_initiation_is_pending_not_success(client, cashfree, ready, db):
    route = accept_transfer(cashfree)

    res = client.post("/admin/payouts", headers=ready["admin"], json={
        "allocation_line_id": ready["line_id"], "transfer_mode": "imps", "remarks": "Wish gift"
    })

    assert res.status_code == 201, res.text
    payout = res.json()["payout"]
    assert payout["status"] == "PENDING"
    assert payout["provider_reference"] == "CF123456"
    assert payout["beneficiary"]["bank_account_number"] == "XXXXXX1191"

    sent = json.loads(route.calls.last.request.content)
    assert sent["transfer_amount"] == 1000.0
    assert sent["transfer_mode"] == "imps"
    assert len(sent["transfer_id"]) <= 40

    stored = db.query(PayoutTransaction).one()
    assert "026291800001191" not in json.dumps(stored.provider_response)
    history = [h.to_status for h in db.query(PayoutStatusHistory).order_by(PayoutStatusHistory.id)]
    assert history == ["INITIATED", "PENDING"]
    assert db.get(PaymentAllocationLine, ready["line_id"]).payout_status == "in_progress"


def test_status_refresh_to_success(client, cashfree, ready, db):
    route = accept_transfer(cashfree)
    payout = client.post("/admin/payouts", headers=ready["admin"],
                         json={"allocation_line_id": ready["line_id"]}).json()["payout"]

    cashfree.get("/transfers").respond(200, json=transfer_body(
        sent_transfer_id(route), "SUCCESS", "COMPLETED", transfer_utr="UTR123"
    ))
    res = client.post(f"/admin/payouts/{payout['id']}/refresh", headers=ready["admin"])

    assert res.json()["status"] == "SUCCESS" and res.json()["utr"] == "UTR123"
    assert db.get(PaymentAllocationLine, ready["line_id"]).payout_status == "paid"

    mine = client.get("/payouts/me", headers=ready["recipient"]).json()
    assert mine["count"] == 1 and mine["payouts"][0]["status"] == "SUCCESS"
    assert "provider_transfer_id" not in mine["payouts"][0]


def test_failed_transfer_then_safe_retry(client, cashfree, ready):
    route = accept_transfer(cashfree, "FAILED", "INSUFFICIENT_BALANCE")
    first = client.post("/admin/payouts", headers=ready["admin"],
                        json={"allocation_line_id": ready["line_id"]}).json()["payout"]
    assert first["status"] == "FAILED" and first["failure_reason"] == "INSUFFICIENT_BALANCE"

    cashfree.get("/transfers").respond(200, json=transfer_body(
        sent_transfer_id(route), "FAILED", "INSUFFICIENT_BALANCE"
    ))
    accept_transfer(cashfree)
    retry = client.post(f"/admin/payouts/{first['id']}/retry", headers=ready["admin"])

    assert retry.status_code == 201, retry.text
    second = retry.json()["payout"]
    assert second["attempt"] == 2 and second["status"] == "PENDING"
    assert second["provider_transfer_id"] != first["provider_transfer_id"]

    # The old attempt can't be retried again
    assert client.post(f"/admin/payouts/{first['id']}/retry", headers=ready["admin"]).status_code == 409


def test_duplicate_request_is_blocked(client, cashfree, ready):
    route = accept_transfer(cashfree)
    body = {"allocation_line_id": ready["line_id"]}

    assert client.post("/admin/payouts", headers=ready["admin"], json=body).status_code == 201
    second = client.post("/admin/payouts", headers=ready["admin"], json=body)

    assert second.status_code == 409
    assert route.call_count == 1


def test_timeout_is_never_treated_as_failure_or_retried_blindly(client, cashfree, ready, db):
    route = cashfree.post("/transfers").mock(side_effect=httpx.ReadTimeout("slow"))
    payout = client.post("/admin/payouts", headers=ready["admin"],
                         json={"allocation_line_id": ready["line_id"]}).json()["payout"]

    assert payout["status"] == "PENDING" and payout["needs_reconciliation"] is True

    # Provider still processing: retry is refused and nothing new is sent
    cashfree.get("/transfers").respond(200, json=transfer_body(
        sent_transfer_id(route), "PENDING", "SENT_TO_BANK"
    ))
    retry = client.post(f"/admin/payouts/{payout['id']}/retry", headers=ready["admin"])
    assert retry.status_code == 409
    assert route.call_count == 1


def test_lost_transfer_fails_only_after_grace_period(client, cashfree, ready, db):
    cashfree.post("/transfers").mock(side_effect=httpx.ReadTimeout("slow"))
    payout = client.post("/admin/payouts", headers=ready["admin"],
                         json={"allocation_line_id": ready["line_id"]}).json()["payout"]
    cashfree.get("/transfers").respond(404, json={"code": "transfer_id_not_found"})

    soon = client.post(f"/admin/payouts/{payout['id']}/refresh", headers=ready["admin"])
    assert soon.json()["status"] == "PENDING"

    db.execute(text("UPDATE payout_transactions SET created_at = created_at - interval '31 minutes'"))
    db.commit()
    later = client.post(f"/admin/payouts/{payout['id']}/refresh", headers=ready["admin"])
    assert later.json()["status"] == "FAILED"
    assert later.json()["failure_reason"] == "transfer_not_found_at_provider"


def test_provider_rejection_at_initiation(client, cashfree, ready):
    cashfree.post("/transfers").respond(404, json={"code": "beneficiary_not_found"})

    payout = client.post("/admin/payouts", headers=ready["admin"],
                         json={"allocation_line_id": ready["line_id"]}).json()["payout"]
    assert payout["status"] == "FAILED" and payout["failure_reason"] == "beneficiary_not_found"


def test_unverified_or_missing_beneficiary_blocked(client, cashfree, admin, make_user):
    _, admin_headers = admin
    pending_user, pending_headers = make_user("p@wisho.test")
    onboard(client, cashfree, pending_headers, status="INITIATED")
    no_account_user, _ = make_user("n@wisho.test")
    route = cashfree.post("/transfers")

    for user, ref in ((pending_user, "o1"), (no_account_user, "o2")):
        line_id = allocate(client, admin_headers, user.id, reference=ref)
        res = client.post("/admin/payouts", headers=admin_headers, json={"allocation_line_id": line_id})
        assert res.status_code == 409
        assert res.json()["detail"] == "Recipient has no verified payout account"
    assert route.call_count == 0


def test_amount_limits(client, cashfree, admin, make_user, monkeypatch):
    from decimal import Decimal

    from app.core.config import settings

    _, admin_headers = admin
    user, headers = make_user("asha@wisho.test")
    onboard(client, cashfree, headers)
    route = cashfree.post("/transfers")

    tiny = allocate(client, admin_headers, user.id, amount="0.50", reference="o1")
    res = client.post("/admin/payouts", headers=admin_headers, json={"allocation_line_id": tiny})
    assert res.status_code == 422

    monkeypatch.setattr(settings, "PAYOUT_MAX_AMOUNT", Decimal("500"))
    big = allocate(client, admin_headers, user.id, amount="1000", reference="o2")
    res = client.post("/admin/payouts", headers=admin_headers, json={"allocation_line_id": big})
    assert res.status_code == 422
    assert route.call_count == 0

    # Zero or negative amounts can't even be allocated
    for amount in ("0", "-10"):
        res = client.post("/admin/allocations", headers=admin_headers, json={
            "payment_reference": f"neg{amount}", "gross_amount": amount,
            "recipients": [{"user_id": user.id, "amount": "1"}],
        })
        assert res.status_code == 422


def test_ordinary_users_cannot_touch_payouts(client, cashfree, ready):
    body = {"allocation_line_id": ready["line_id"]}
    assert client.post("/admin/payouts", headers=ready["recipient"], json=body).status_code == 403
    assert client.get("/admin/payouts", headers=ready["recipient"]).status_code == 403
    assert client.post("/admin/payouts", json=body).status_code == 401


def test_reconcile_pending(client, cashfree, ready):
    route = accept_transfer(cashfree)
    client.post("/admin/payouts", headers=ready["admin"], json={"allocation_line_id": ready["line_id"]})
    cashfree.get("/transfers").respond(200, json=transfer_body(
        sent_transfer_id(route), "SUCCESS", "COMPLETED"
    ))

    res = client.post("/admin/payouts/reconcile", headers=ready["admin"])
    assert res.json() == {"checked": 1, "updated": 1, "errors": 0}
    listed = client.get("/admin/payouts?status=SUCCESS", headers=ready["admin"]).json()
    assert listed["count"] == 1
