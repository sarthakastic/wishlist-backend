import json

import httpx

from app.models import PayoutBeneficiary
from tests.conftest import beneficiary_body

BANK = {"name": "Asha Rao", "bank_account_number": "026291800001191", "bank_ifsc": "yesb0000262"}


def created_id(route) -> str:
    return json.loads(route.calls.last.request.content)["beneficiary_id"]


def echo_create(status="VERIFIED"):
    def handler(request: httpx.Request):
        sent = json.loads(request.content)
        return httpx.Response(201, json=beneficiary_body(sent["beneficiary_id"], status))
    return handler


def test_create_success_masks_and_stores_no_account_number(client, cashfree, make_user, db):
    user, headers = make_user("asha@wisho.test")
    route = cashfree.post("/beneficiary").mock(side_effect=echo_create())

    res = client.post("/beneficiaries/me", json=BANK, headers=headers)

    assert res.status_code == 201, res.text
    data = res.json()["beneficiary"]
    assert data["bank_account_number"] == "XXXXXX1191"
    assert data["bank_ifsc"] == "YESB0000262"
    assert data["verification_status"] == "verified"
    assert data["payout_eligible"] is True
    assert "026291800001191" not in res.text

    sent = json.loads(route.calls.last.request.content)
    assert sent["beneficiary_id"].startswith(f"wsh_u{user.id}_")
    assert sent["beneficiary_instrument_details"] == {
        "bank_account_number": "026291800001191", "bank_ifsc": "YESB0000262"
    }
    assert sent["beneficiary_contact_details"]["beneficiary_email"] == "asha@wisho.test"

    row = db.query(PayoutBeneficiary).one()
    stored = " ".join(str(v) for v in row.__dict__.values())
    assert "026291800001191" not in stored and row.account_last4 == "1191"

    me = client.get("/beneficiaries/me", headers=headers)
    assert me.status_code == 200 and me.json()["bank_account_number"] == "XXXXXX1191"


def test_duplicate_request_does_not_create_second_beneficiary(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    route = cashfree.post("/beneficiary").mock(side_effect=echo_create())

    first = client.post("/beneficiaries/me", json=BANK, headers=headers)
    second = client.post("/beneficiaries/me", json=BANK, headers=headers)

    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["beneficiary"]["id"] == second.json()["beneficiary"]["id"]
    assert route.call_count == 1

    other = {**BANK, "bank_account_number": "123456789012"}
    res = client.post("/beneficiaries/me", json=other, headers=headers)
    assert res.status_code == 409


def test_same_account_cannot_be_linked_to_two_users(client, cashfree, make_user):
    _, first = make_user("a@wisho.test")
    _, second = make_user("b@wisho.test")
    cashfree.post("/beneficiary").mock(side_effect=echo_create())

    assert client.post("/beneficiaries/me", json=BANK, headers=first).status_code == 201
    res = client.post("/beneficiaries/me", json=BANK, headers=second)
    assert res.status_code == 409
    assert "another account" in res.json()["detail"]


def test_invalid_details_rejected_before_calling_provider(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    route = cashfree.post("/beneficiary")

    bad_ifsc = client.post("/beneficiaries/me", json={**BANK, "bank_ifsc": "YESB1234"}, headers=headers)
    bad_account = client.post("/beneficiaries/me", json={**BANK, "bank_account_number": "12-34"}, headers=headers)
    both = client.post("/beneficiaries/me", json={**BANK, "vpa": "asha@okaxis"}, headers=headers)
    bad_name = client.post("/beneficiaries/me", json={**BANK, "name": "Asha 123"}, headers=headers)

    for res in (bad_ifsc, bad_account, both, bad_name):
        assert res.status_code == 422
    assert route.call_count == 0


def test_provider_rejection_is_reported_safely(client, cashfree, make_user, db):
    _, headers = make_user("asha@wisho.test")
    cashfree.post("/beneficiary").respond(
        400, json={"type": "invalid_request_error", "code": "bank_ifsc_invalid",
                   "message": "bank_ifsc : YESB0000262 is invalid"}
    )

    res = client.post("/beneficiaries/me", json=BANK, headers=headers)

    assert res.status_code == 422
    assert res.json()["detail"] == "IFSC code is not valid"
    row = db.query(PayoutBeneficiary).one()
    assert row.is_active is False and row.failure_reason == "bank_ifsc_invalid"
    # A failed attempt doesn't block trying again
    assert client.get("/beneficiaries/me", headers=headers).status_code == 404


def test_unverified_beneficiary_is_not_payout_eligible_until_refresh(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    route = cashfree.post("/beneficiary").mock(side_effect=echo_create("INITIATED"))

    res = client.post("/beneficiaries/me", json=BANK, headers=headers)
    assert res.json()["beneficiary"]["payout_eligible"] is False
    assert res.json()["beneficiary"]["verification_status"] == "pending"

    cashfree.get("/beneficiary").respond(200, json=beneficiary_body(created_id(route), "VERIFIED"))
    refreshed = client.post("/beneficiaries/me/refresh", headers=headers)
    assert refreshed.json()["payout_eligible"] is True


def test_timeout_then_retry_reuses_the_same_beneficiary_id(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    route = cashfree.post("/beneficiary").mock(side_effect=httpx.ReadTimeout("slow"))

    first = client.post("/beneficiaries/me", json=BANK, headers=headers)
    assert first.status_code == 202
    assert first.json()["beneficiary"]["payout_eligible"] is False
    beneficiary_id = created_id(route)

    # The first request did reach Cashfree
    cashfree.get("/beneficiary").respond(200, json=beneficiary_body(beneficiary_id))
    second = client.post("/beneficiaries/me", json=BANK, headers=headers)

    assert second.status_code == 201
    assert second.json()["beneficiary"]["beneficiary_id"] == beneficiary_id
    assert route.call_count == 1


def test_existing_id_conflict_is_adopted(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    route = cashfree.post("/beneficiary").respond(
        409, json={"code": "beneficiary_id_already_exists", "message": "exists"}
    )
    cashfree.get("/beneficiary").mock(
        side_effect=lambda request: httpx.Response(
            200, json=beneficiary_body(request.url.params["beneficiary_id"])
        )
    )

    res = client.post("/beneficiaries/me", json=BANK, headers=headers)
    assert res.status_code == 201
    assert res.json()["beneficiary"]["beneficiary_id"] == created_id(route)


def test_users_cannot_see_each_others_details(client, cashfree, make_user):
    _, owner = make_user("a@wisho.test")
    _, other = make_user("b@wisho.test")
    cashfree.post("/beneficiary").mock(side_effect=echo_create())
    created = client.post("/beneficiaries/me", json=BANK, headers=owner).json()["beneficiary"]

    assert client.get("/beneficiaries/me", headers=other).status_code == 404
    assert client.get(f"/admin/beneficiaries/{created['id']}", headers=other).status_code == 403
    assert client.get("/beneficiaries/me").status_code == 401


def test_replace_and_remove(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    cashfree.post("/beneficiary").mock(side_effect=echo_create())
    delete = cashfree.delete("/beneficiary").mock(
        side_effect=lambda request: httpx.Response(
            200, json=beneficiary_body(request.url.params["beneficiary_id"], "DELETED")
        )
    )
    old = client.post("/beneficiaries/me", json=BANK, headers=headers).json()["beneficiary"]

    upi = {"name": "Asha Rao", "vpa": "Asha.Rao@okaxis"}
    replaced = client.put("/beneficiaries/me", json=upi, headers=headers)
    assert replaced.status_code == 201, replaced.text
    new = replaced.json()["beneficiary"]
    assert new["instrument_type"] == "upi" and new["vpa"] == "as***@okaxis"
    assert new["beneficiary_id"] != old["beneficiary_id"]
    assert delete.calls.last.request.url.params["beneficiary_id"] == old["beneficiary_id"]

    removed = client.delete("/beneficiaries/me", headers=headers)
    assert removed.status_code == 200
    assert client.get("/beneficiaries/me", headers=headers).status_code == 404


def test_rate_limit(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    cashfree.post("/beneficiary").respond(400, json={"code": "bank_account_number_invalid"})

    codes = [client.post("/beneficiaries/me", json=BANK, headers=headers).status_code for _ in range(6)]
    assert codes[:5] == [422] * 5 and codes[5] == 429


def test_payouts_disabled_on_account(client, cashfree, make_user):
    _, headers = make_user("asha@wisho.test")
    cashfree.post("/beneficiary").respond(403, json={"code": "apis_not_enabled"})

    res = client.post("/beneficiaries/me", json=BANK, headers=headers)
    assert res.status_code == 503
    assert "test_client_secret" not in res.text
