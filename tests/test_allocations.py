from decimal import Decimal

import pytest

from app.schemas import AllocationRecipient
from app.services.allocation_service import AllocationError, calculate_allocation



def test_fixed_amounts_example_from_brief():
    result = calculate_allocation(
        Decimal("5000"),
        [AllocationRecipient(user_id=1, amount=Decimal("3500")),
         AllocationRecipient(user_id=2, amount=Decimal("1000"))]
    )
    assert result.lines == [(1, Decimal("3500.00")), (2, Decimal("1000.00"))]
    assert result.commission_amount == Decimal("500.00")


def test_weights_with_commission_never_lose_a_paisa():
    result = calculate_allocation(
        Decimal("100.00"),
        [AllocationRecipient(user_id=u, weight=Decimal(1)) for u in (1, 2, 3)],
        Decimal("10")
    )
    shares = [amount for _, amount in result.lines]
    assert result.commission_amount == Decimal("10.00")
    assert shares == [Decimal("30.00")] * 3

    odd = calculate_allocation(
        Decimal("100.01"),
        [AllocationRecipient(user_id=u, weight=Decimal(1)) for u in (1, 2, 3)],
        Decimal("7.5")
    )
    total = sum(a for _, a in odd.lines) + odd.commission_amount
    assert total == Decimal("100.01")
    assert max(a for _, a in odd.lines) - min(a for _, a in odd.lines) <= Decimal("0.01")


def test_default_commission_comes_from_settings(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PLATFORM_COMMISSION_PERCENT", Decimal("12.5"))
    result = calculate_allocation(
        Decimal("800"), [AllocationRecipient(user_id=1, weight=Decimal(1))]
    )
    assert result.commission_amount == Decimal("100.00")
    assert result.rule["commission_percent"] == "12.5"


def test_amounts_exceeding_payment_rejected():
    with pytest.raises(AllocationError):
        calculate_allocation(
            Decimal("100"), [AllocationRecipient(user_id=1, amount=Decimal("100.01"))]
        )


def test_share_rounding_to_zero_rejected():
    with pytest.raises(AllocationError):
        calculate_allocation(
            Decimal("0.02"),
            [AllocationRecipient(user_id=u, weight=Decimal(1)) for u in (1, 2, 3)],
            Decimal("0")
        )


def test_negative_amount_rejected_by_schema():
    with pytest.raises(ValueError):
        AllocationRecipient(user_id=1, amount=Decimal("-5"))


def test_allocation_api(client, admin, make_user):
    _, admin_headers = admin
    a, _ = make_user("a@wisho.test")
    b, b_headers = make_user("b@wisho.test")
    body = {
        "payment_reference": "order_1",
        "gross_amount": "5000",
        "recipients": [
            {"user_id": a.id, "amount": "3500"},
            {"user_id": b.id, "amount": "1000"},
        ],
    }

    assert client.post("/admin/allocations", json=body, headers=b_headers).status_code == 403

    res = client.post("/admin/allocations", json=body, headers=admin_headers)
    assert res.status_code == 201, res.text
    allocation = res.json()["allocation"]
    assert allocation["commission_amount"] == 500
    assert [line["amount"] for line in allocation["lines"]] == [3500, 1000]
    assert all(line["payout_status"] == "unpaid" for line in allocation["lines"])

    again = client.post("/admin/allocations", json=body, headers=admin_headers)
    assert again.status_code == 409

    mixed = {**body, "payment_reference": "order_2",
             "recipients": [{"user_id": a.id, "amount": "10"}, {"user_id": b.id, "weight": "1"}]}
    assert client.post("/admin/allocations", json=mixed, headers=admin_headers).status_code == 422

    unknown = {**body, "payment_reference": "order_3", "recipients": [{"user_id": 999, "amount": "1"}]}
    res = client.post("/admin/allocations", json=unknown, headers=admin_headers)
    assert res.status_code == 404 and res.json()["detail"] == "Users not found: [999]"
