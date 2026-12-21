"""Reserving a wish to gift it in person."""
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models import Contribution, Item
from tests.test_contributions import contribute, contributor, wisher  # noqa: F401


def url(wisher, suffix=""):
    return f"/workspaces/{wisher['workspace_id']}/items/{wisher['item_id']}{suffix}"


def reserve(client, wisher, headers):
    return client.post(url(wisher, "/reservation"), headers=headers)


def test_reserve_shows_who_only_to_the_gifter(client, wisher, contributor, make_user):
    _, gifter = contributor
    _, other = make_user("meera@wisho.test")

    res = reserve(client, wisher, gifter)
    assert res.status_code == 200, res.text
    assert res.json()["item"]["reservation"]["by_you"] is True

    for headers in (other, wisher["headers"]):
        body = client.get(url(wisher), headers=headers).json()
        assert body["reservation"]["by_you"] is False
        # The surprise stays a surprise: no id, name or email of the gifter
        assert set(body["reservation"]) == {"by_you", "until"}


def test_reserved_wish_takes_no_contributions(client, cashfree_pg, wisher, contributor, make_user, db):
    _, gifter = contributor
    _, other = make_user("meera@wisho.test")
    reserve(client, wisher, gifter)

    res, route = contribute(client, cashfree_pg, other, wisher["item_id"], "100")

    assert res.status_code == 409 and "in person" in res.json()["detail"]
    assert not route.called
    assert db.query(Contribution).count() == 0
    summary = client.get(f"/workspaces/{wisher['workspace_id']}/contributions", headers=other).json()
    assert summary["items"][0]["reserved"] is True


def test_reserve_rules(client, cashfree_pg, wisher, contributor, make_user):
    _, gifter = contributor
    _, other = make_user("meera@wisho.test")

    assert reserve(client, wisher, wisher["headers"]).status_code == 400  # own wish
    assert reserve(client, wisher, gifter).status_code == 200
    assert reserve(client, wisher, gifter).status_code == 200  # already yours: no-op
    assert reserve(client, wisher, other).status_code == 409  # taken


@pytest.mark.parametrize("case", ["paid_or_paying", "fulfilled", "private"])
def test_cannot_reserve(case, client, cashfree_pg, wisher, contributor, make_user):
    _, gifter = contributor
    expected = {"paid_or_paying": 409, "fulfilled": 409, "private": 403}[case]

    if case == "paid_or_paying":
        _, payer = make_user("meera@wisho.test")
        res, _ = contribute(client, cashfree_pg, payer, wisher["item_id"], "100")
        assert res.status_code == 201
    elif case == "fulfilled":
        client.put(url(wisher), headers=wisher["headers"], json={"status": "finished"})
    elif case == "private":
        client.put(f"/workspaces/{wisher['workspace_id']}", headers=wisher["headers"],
                   json={"visibility": "private"})

    assert reserve(client, wisher, gifter).status_code == expected


def test_release(client, wisher, contributor, make_user):
    _, gifter = contributor
    _, other = make_user("meera@wisho.test")
    reserve(client, wisher, gifter)

    assert client.delete(url(wisher, "/reservation"), headers=other).status_code == 403
    res = client.delete(url(wisher, "/reservation"), headers=gifter)
    assert res.status_code == 200 and res.json()["item"]["reservation"] is None

    # The owner can release a reservation too, e.g. if the gifter forgot about it
    reserve(client, wisher, gifter)
    res = client.delete(url(wisher, "/reservation"), headers=wisher["headers"])
    assert res.status_code == 200 and res.json()["item"]["reservation"] is None


def test_expired_reservation_frees_the_wish(client, cashfree_pg, wisher, contributor, make_user, db):
    _, gifter = contributor
    _, other = make_user("meera@wisho.test")
    reserve(client, wisher, gifter)
    db.query(Item).update({"reserved_until": datetime.now(timezone.utc) - timedelta(minutes=1)})
    db.commit()

    assert client.get(url(wisher), headers=other).json()["reservation"] is None
    res, _ = contribute(client, cashfree_pg, other, wisher["item_id"], "100")
    assert res.status_code == 201, res.text


def test_reservations_per_wishlist_are_capped(client, wisher, contributor, monkeypatch):
    _, gifter = contributor
    monkeypatch.setattr(settings, "RESERVATION_MAX_PER_WISHLIST", 1)
    second = client.post(f"/workspaces/{wisher['workspace_id']}/items", headers=wisher["headers"],
                         json={"name": "Tripod", "amount": "500"}).json()["item"]["id"]

    assert reserve(client, wisher, gifter).status_code == 200
    res = client.post(f"/workspaces/{wisher['workspace_id']}/items/{second}/reservation",
                      headers=gifter)
    assert res.status_code == 409 and "at most 1" in res.json()["detail"]
