import json

import httpx

from tests.conftest import beneficiary_body

BANK = {"name": "Asha Rao", "bank_account_number": "026291800001191", "bank_ifsc": "YESB0000262"}


def onboard(client, cashfree, headers, status="VERIFIED") -> dict:
    cashfree.post("/beneficiary").mock(
        side_effect=lambda request: httpx.Response(
            201, json=beneficiary_body(json.loads(request.content)["beneficiary_id"], status)
        )
    )
    res = client.post("/beneficiaries/me", json=BANK, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()["beneficiary"]


def allocate(client, admin_headers, recipient_id, amount="1000", reference="order_1") -> int:
    res = client.post("/admin/allocations", headers=admin_headers, json={
        "payment_reference": reference,
        "gross_amount": amount,
        "recipients": [{"user_id": recipient_id, "amount": amount}],
    })
    assert res.status_code == 201, res.text
    return res.json()["allocation"]["lines"][0]["id"]


def sent_transfer_id(route) -> str:
    return json.loads(route.calls.last.request.content)["transfer_id"]
