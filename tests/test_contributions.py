import json
from decimal import Decimal

import httpx
import pytest

from app.models import Contribution, ReceivingAccount, WebhookEvent
from tests.conftest import PG_SECRET, sign_webhook

WEBHOOK_URL = "/webhooks/cashfree/pg"
KYC = {
    "account_holder": "Asha Rao",
    "phone": "9876543210",
    "pan": "abcpv1234d",
    "bank_account_number": "026291800001191",
    "bank_ifsc": "yesb0000262",
}
PHONE = "9123456780"


def vendor_body(vendor_id: str, status: str = "IN_BANK_VALIDATION") -> dict:
    return {
        "vendor_id": vendor_id,
        "status": status,
        "name": "Asha Rao",
        "email": "asha@wisho.test",
        "phone": "9876543210",
        "bank": {"account_number": "026291800001191", "account_holder": "Asha Rao",
                 "ifsc": "YESB0000262"},
        "kyc_details": {"account_type": "Individual", "pan": "ABCPV1234D"},
    }


def order_body(order_id: str, amount, status: str = "ACTIVE") -> dict:
    return {
        "cf_order_id": "2149460581",
        "order_id": order_id,
        "order_amount": float(amount),
        "order_status": status,
        "payment_session_id": f"session_{order_id}",
        "customer_details": {"customer_phone": PHONE, "customer_email": "ravi@wisho.test"},
    }


def payment_event(order_id: str, amount, event_type="PAYMENT_SUCCESS_WEBHOOK",
                  status="SUCCESS") -> dict:
    return {
        "type": event_type,
        "event_time": "2026-11-27T10:00:00+05:30",
        "data": {
            "order": {"order_id": order_id, "order_amount": float(amount),
                      "order_currency": "INR"},
            "payment": {
                "cf_payment_id": "1453002795",
                "payment_status": status,
                "payment_amount": float(amount),
                "payment_message": "00::Transaction success",
                "bank_reference": "234928698581",
                "payment_group": "upi",
                "payment_method": {"upi": {"upi_id": "ravi@ybl"}},
            },
            "customer_details": {"customer_phone": PHONE, "customer_email": "ravi@wisho.test"},
        },
    }


def mock_vendor_create(cashfree_pg, status="IN_BANK_VALIDATION"):
    return cashfree_pg.post("/easy-split/vendors").mock(
        side_effect=lambda request: httpx.Response(
            200, json=vendor_body(json.loads(request.content)["vendor_id"], status)
        )
    )


def mock_order_create(cashfree_pg):
    return cashfree_pg.post("/orders").mock(
        side_effect=lambda request: httpx.Response(200, json=order_body(
            json.loads(request.content)["order_id"], json.loads(request.content)["order_amount"]
        ))
    )


@pytest.fixture
def wisher(client, cashfree_pg, make_user):
    """A wisher with an ACTIVE receiving account and a public wishlist with one ₹1000 wish."""
    user, headers = make_user("asha@wisho.test", "Asha Rao")
    mock_vendor_create(cashfree_pg, status="ACTIVE")
    assert client.post("/receiving-account/me", json=KYC, headers=headers).status_code == 201

    workspace = client.post("/workspaces", headers=headers,
                            json={"name": "Asha's birthday", "visibility": "public"}).json()
    workspace_id = workspace["workspace"]["id"]
    item = client.post(f"/workspaces/{workspace_id}/items", headers=headers,
                       json={"name": "Camera", "amount": "1000"}).json()["item"]
    return {"user": user, "headers": headers, "workspace_id": workspace_id, "item_id": item["id"]}


@pytest.fixture
def contributor(make_user):
    return make_user("ravi@wisho.test", "Ravi Kumar")


def contribute(client, cashfree_pg, headers, item_id, amount="500", **extra):
    route = mock_order_create(cashfree_pg)
    res = client.post("/contributions", headers=headers,
                      json={"item_id": item_id, "amount": amount, "phone": PHONE, **extra})
    return res, route


# --- Receiving account ------------------------------------------------------------

def test_receiving_account_created_as_easy_split_vendor(client, cashfree_pg, make_user, db):
    _, headers = make_user("asha@wisho.test")
    route = mock_vendor_create(cashfree_pg)

    res = client.post("/receiving-account/me", json=KYC, headers=headers)

    assert res.status_code == 201, res.text
    account = res.json()["account"]
    assert account["status"] == "pending" and account["can_receive"] is False
    assert account["bank_account_number"] == "XXXXXX1191"
    assert account["pan"] == "XXXXXX234D"
    assert "026291800001191" not in res.text and "ABCPV1234D" not in res.text.upper()

    sent = json.loads(route.calls.last.request.content)
    assert sent["verify_account"] is True
    # T+2: next-day (1) is not enabled on the live account and gets the vendor rejected
    assert sent["schedule_option"] == 2
    assert sent["kyc_details"] == {
        "account_type": "INDIVIDUAL", "business_type": "Miscellaneous", "pan": "ABCPV1234D"
    }
    assert sent["bank"]["ifsc"] == "YESB0000262"

    stored = db.query(ReceivingAccount).one()
    assert stored.pan_last4 == "234D" and stored.account_last4 == "1191"


def test_refresh_turns_account_active(client, cashfree_pg, make_user):
    _, headers = make_user("asha@wisho.test")
    mock_vendor_create(cashfree_pg)
    client.post("/receiving-account/me", json=KYC, headers=headers)
    cashfree_pg.get(url__regex=r"/easy-split/vendors/wshv_.*").mock(
        side_effect=lambda request: httpx.Response(
            200, json=vendor_body(request.url.path.rsplit("/", 1)[-1], "ACTIVE")
        )
    )

    res = client.post("/receiving-account/me/refresh", headers=headers)

    assert res.json()["status"] == "active" and res.json()["can_receive"] is True


def test_failed_bank_validation_can_be_resubmitted(client, cashfree_pg, make_user):
    _, headers = make_user("asha@wisho.test")
    mock_vendor_create(cashfree_pg, status="BANK_VALIDATION_FAILED")

    first = client.post("/receiving-account/me", json=KYC, headers=headers).json()["account"]
    assert first["status"] == "failed" and "verify" in first["status_reason"]

    mock_vendor_create(cashfree_pg, status="IN_BANK_VALIDATION")
    second = client.post("/receiving-account/me", json=KYC, headers=headers)
    assert second.status_code == 201 and second.json()["account"]["id"] != first["id"]


def test_second_account_needs_replace(client, cashfree_pg, make_user):
    _, headers = make_user("asha@wisho.test")
    mock_vendor_create(cashfree_pg)
    client.post("/receiving-account/me", json=KYC, headers=headers)

    assert client.post("/receiving-account/me", json=KYC, headers=headers).status_code == 409
    replaced = client.put("/receiving-account/me", json={**KYC, "bank_account_number": "1234567890"},
                          headers=headers)
    assert replaced.status_code == 201
    assert replaced.json()["account"]["bank_account_number"] == "XXXXXX7890"


def test_provider_rejection_is_safe_and_leaves_no_account(client, cashfree_pg, make_user):
    _, headers = make_user("asha@wisho.test")
    cashfree_pg.post("/easy-split/vendors").mock(return_value=httpx.Response(400, json={
        "code": "kyc_details.pan_invalid",
        "message": "kyc_details.pan : invalid. Value received: ABCPV1234D",
        "type": "invalid_request_error",
    }))

    res = client.post("/receiving-account/me", json=KYC, headers=headers)

    assert res.status_code == 422 and res.json() == {"detail": "PAN is not valid"}
    assert client.get("/receiving-account/me", headers=headers).status_code == 404


def test_timeout_keeps_account_pending_until_refresh(client, cashfree_pg, make_user):
    _, headers = make_user("asha@wisho.test")
    cashfree_pg.post("/easy-split/vendors").mock(side_effect=httpx.ReadTimeout("slow"))

    res = client.post("/receiving-account/me", json=KYC, headers=headers)
    assert res.status_code == 202 and res.json()["account"]["status"] == "pending"

    cashfree_pg.get(url__regex=r"/easy-split/vendors/.*").mock(return_value=httpx.Response(
        400, json={"code": "api_request_failed", "message": "vendor does not exist"}
    ))
    refreshed = client.post("/receiving-account/me/refresh", headers=headers).json()
    assert refreshed["status"] == "failed" and "again" in refreshed["status_reason"]


def test_invalid_kyc_rejected_before_provider(client, cashfree_pg, make_user):
    _, headers = make_user("asha@wisho.test")
    route = mock_vendor_create(cashfree_pg)

    for bad in ({**KYC, "pan": "12345"}, {**KYC, "vpa": "asha@upi"}, {**KYC, "phone": "12345"}):
        assert client.post("/receiving-account/me", json=bad, headers=headers).status_code == 422
    assert not route.called


def test_pg_not_configured_returns_503(client, make_user, monkeypatch):
    from app.api import deps
    from app.core.config import settings

    monkeypatch.setattr(settings, "CASHFREE_PG_TEST_APP_ID", None)
    monkeypatch.setattr(deps, "_payment_gateway", None)
    _, headers = make_user("asha@wisho.test")

    res = client.post("/receiving-account/me", json=KYC, headers=headers)
    assert res.status_code == 503 and res.json() == {"detail": "Contributions are not configured"}


# --- Starting a contribution ----------------------------------------------------

def test_contribution_creates_split_order(client, cashfree_pg, wisher, contributor, db):
    _, headers = contributor

    res, route = contribute(client, cashfree_pg, headers, wisher["item_id"], "500",
                            message="Happy birthday!")

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["contribution"]["status"] == "CREATED"
    assert body["checkout"]["mode"] == "sandbox"
    assert body["checkout"]["payment_session_id"].startswith("session_wsh_c_")
    assert "recipient_amount" not in body["contribution"]

    sent = json.loads(route.calls.last.request.content)
    account = db.query(ReceivingAccount).one()
    assert sent["order_amount"] == 500.0
    # No commission by default: the wisher's vendor gets the whole amount
    assert sent["order_splits"] == [{"vendor_id": account.vendor_id, "amount": 500.0}]
    assert sent["customer_details"]["customer_phone"] == PHONE
    assert sent["order_meta"]["return_url"].endswith(f"/contributions/{body['contribution']['id']}")
    assert "notify_url" not in sent["order_meta"]

    stored = db.query(Contribution).one()
    assert (stored.commission_amount, stored.recipient_amount) == (Decimal("0.00"), Decimal("500.00"))
    assert "session_wsh" not in json.dumps(stored.provider_response)


def test_open_checkout_holds_the_remaining_amount(client, cashfree_pg, wisher, contributor, make_user):
    _, headers = contributor
    contribute(client, cashfree_pg, headers, wisher["item_id"], "800")
    _, other = make_user("meera@wisho.test")

    res, _ = contribute(client, cashfree_pg, other, wisher["item_id"], "300")
    assert res.status_code == 422 and "₹200" in res.json()["detail"]

    summary = client.get(f"/workspaces/{wisher['workspace_id']}/contributions", headers=other).json()
    assert summary["receiving_enabled"] is True
    assert summary["items"][0]["raised"] == 0 and summary["items"][0]["remaining"] == 200


@pytest.mark.parametrize("case", ["own_wish", "not_receiving", "private", "fulfilled", "too_small"])
def test_contribution_rejected(case, client, cashfree_pg, wisher, contributor, db):
    _, headers = contributor
    item_id = wisher["item_id"]
    expected = {"own_wish": 400, "not_receiving": 409, "private": 403,
                "fulfilled": 409, "too_small": 422}[case]
    amount = "0.50" if case == "too_small" else "100"

    if case == "own_wish":
        headers = wisher["headers"]
    elif case == "not_receiving":
        db.query(ReceivingAccount).update({"status": "pending"})
        db.commit()
    elif case == "private":
        client.put(f"/workspaces/{wisher['workspace_id']}", headers=wisher["headers"],
                   json={"visibility": "private"})
    elif case == "fulfilled":
        client.put(f"/workspaces/{wisher['workspace_id']}/items/{item_id}",
                   headers=wisher["headers"], json={"status": "finished"})

    res, route = contribute(client, cashfree_pg, headers, item_id, amount)

    assert res.status_code == expected, res.text
    assert not route.called
    assert db.query(Contribution).count() == 0


def test_order_timeout_flags_reconciliation(client, cashfree_pg, wisher, contributor, admin, db):
    _, headers = contributor
    _, admin_headers = admin
    cashfree_pg.post("/orders").mock(side_effect=httpx.ReadTimeout("slow"))

    res = client.post("/contributions", headers=headers,
                      json={"item_id": wisher["item_id"], "amount": "100", "phone": PHONE})
    assert res.status_code == 504
    assert db.query(Contribution).one().needs_reconciliation is True

    cashfree_pg.get(url__regex=r"/orders/wsh_c_[0-9a-f]+$").mock(return_value=httpx.Response(
        404, json={"code": "order_not_found", "message": "Order Reference Id does not exist"}
    ))
    result = client.post("/admin/contributions/reconcile", headers=admin_headers).json()
    assert result == {"checked": 1, "changed": 1}
    db.expire_all()
    stored = db.query(Contribution).one()
    assert stored.status == "FAILED" and stored.needs_reconciliation is False


# --- Confirming payment -----------------------------------------------------------

@pytest.fixture
def open_contribution(client, cashfree_pg, wisher, contributor):
    _, headers = contributor
    res, _ = contribute(client, cashfree_pg, headers, wisher["item_id"], "1000", is_anonymous=True)
    contribution = res.json()["contribution"]
    order_id = res.json()["checkout"]["order_id"]
    return {"id": contribution["id"], "order_id": order_id, "headers": headers}


def test_signed_success_webhook_marks_paid_and_fulfils_wish(client, open_contribution, wisher, db):
    raw, headers = sign_webhook(payment_event(open_contribution["order_id"], 1000), secret=PG_SECRET)

    res = client.post(WEBHOOK_URL, content=raw, headers=headers)

    assert res.json() == {"status": "processed"}
    mine = client.get(f"/contributions/{open_contribution['id']}",
                      headers=open_contribution["headers"]).json()
    assert mine["status"] == "PAID" and mine["checkout"] is None
    item = client.get(f"/workspaces/{wisher['workspace_id']}/items/{wisher['item_id']}",
                      headers=wisher["headers"]).json()
    assert item["status"] == "finished"

    stored = db.query(WebhookEvent).one()
    assert PHONE not in json.dumps(stored.payload) and "ravi@ybl" not in json.dumps(stored.payload)


def test_webhook_rejects_bad_signature_and_dedupes(client, open_contribution, db):
    raw, headers = sign_webhook(payment_event(open_contribution["order_id"], 1000), secret=PG_SECRET)
    _, wrongly_signed = sign_webhook(raw, secret="some_other_secret")

    assert client.post(WEBHOOK_URL, content=raw, headers=wrongly_signed).status_code == 401
    assert client.post(WEBHOOK_URL, content=raw, headers=headers).json() == {"status": "processed"}
    assert client.post(WEBHOOK_URL, content=raw, headers=headers).json() == {"status": "duplicate"}
    assert db.query(WebhookEvent).count() == 1


def test_webhook_amount_mismatch_is_not_paid(client, open_contribution, db):
    raw, headers = sign_webhook(payment_event(open_contribution["order_id"], 1), secret=PG_SECRET)

    client.post(WEBHOOK_URL, content=raw, headers=headers)

    stored = db.query(Contribution).one()
    assert stored.status == "CREATED" and stored.needs_reconciliation is True


def test_failed_payment_keeps_checkout_open(client, open_contribution, cashfree_pg):
    raw, headers = sign_webhook(payment_event(
        open_contribution["order_id"], 1000, "PAYMENT_FAILED_WEBHOOK", "FAILED"
    ), secret=PG_SECRET)
    client.post(WEBHOOK_URL, content=raw, headers=headers)
    cashfree_pg.get(f"/orders/{open_contribution['order_id']}").mock(
        return_value=httpx.Response(200, json=order_body(open_contribution["order_id"], 1000))
    )

    mine = client.get(f"/contributions/{open_contribution['id']}",
                      headers=open_contribution["headers"]).json()

    assert mine["status"] == "CREATED" and mine["failure_reason"]
    assert mine["checkout"]["order_id"] == open_contribution["order_id"]


def test_status_check_confirms_payment_with_cashfree(client, open_contribution, cashfree_pg, wisher):
    order_id = open_contribution["order_id"]
    cashfree_pg.get(f"/orders/{order_id}").mock(
        return_value=httpx.Response(200, json=order_body(order_id, 1000, "PAID"))
    )
    cashfree_pg.get(f"/orders/{order_id}/payments").mock(return_value=httpx.Response(200, json=[
        {"cf_payment_id": 99, "payment_status": "FAILED", "payment_amount": 1000},
        {"cf_payment_id": 100, "payment_status": "SUCCESS", "payment_amount": 1000,
         "payment_group": "upi", "bank_reference": "UTR1"},
    ]))

    mine = client.get(f"/contributions/{open_contribution['id']}",
                      headers=open_contribution["headers"]).json()
    assert mine["status"] == "PAID" and mine["payment_method"] == "upi"

    received = client.get("/contributions/received", headers=wisher["headers"]).json()
    entry = received["contributions"][0]
    assert entry["recipient_amount"] == 1000 and entry["commission_amount"] == 0
    # Anonymous: the wisher doesn't see who paid
    assert entry["contributor"] is None


def test_expired_order(client, open_contribution, cashfree_pg):
    order_id = open_contribution["order_id"]
    cashfree_pg.get(f"/orders/{order_id}").mock(
        return_value=httpx.Response(200, json=order_body(order_id, 1000, "EXPIRED"))
    )

    mine = client.get(f"/contributions/{open_contribution['id']}",
                      headers=open_contribution["headers"]).json()
    assert mine["status"] == "EXPIRED" and mine["checkout"] is None


def test_contribution_hidden_from_outsiders(client, open_contribution, make_user):
    _, outsider = make_user("nosy@wisho.test")

    assert client.get(f"/contributions/{open_contribution['id']}", headers=outsider).status_code == 404


def test_configured_commission_is_split_out(client, cashfree_pg, wisher, contributor, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "CONTRIBUTION_COMMISSION_PERCENT", Decimal("10"))
    _, headers = contributor

    res, route = contribute(client, cashfree_pg, headers, wisher["item_id"], "500")

    assert res.status_code == 201
    assert json.loads(route.calls.last.request.content)["order_splits"][0]["amount"] == 450.0
