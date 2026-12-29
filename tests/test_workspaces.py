def test_list_includes_your_role(client, make_user):
    _, owner = make_user("asha@example.com", "Asha")
    _, editor = make_user("ravi@example.com", "Ravi")
    _, viewer = make_user("meera@example.com", "Meera")

    # People invited at creation become editors once they accept
    res = client.post("/workspaces", headers=owner, json={
        "name": "Shared", "visibility": "private", "contributor_emails": ["ravi@example.com"],
    })
    assert res.status_code == 200, res.text
    shared = res.json()["workspace"]["id"]
    added = client.post(f"/workspaces/{shared}/contributors", headers=owner,
                        json={"email": "meera@example.com", "role": "viewer"})
    assert added.status_code in (200, 201), added.text
    for headers in (editor, viewer):
        [invitation] = client.get("/invitations", headers=headers).json()["invitations"]
        assert client.post(f"/invitations/{invitation['id']}/accept", headers=headers).status_code == 200

    public = client.post("/workspaces", headers=viewer,
                         json={"name": "Open", "visibility": "public"}).json()["workspace"]["id"]

    def roles(headers):
        res = client.get("/workspaces", headers=headers)
        assert res.status_code == 200
        return {w["id"]: w["your_role"] for w in res.json()["workspaces"]}

    # None: not a member, listed only because the wishlist is public
    assert roles(owner) == {shared: "owner", public: None}
    assert roles(editor) == {shared: "editor", public: None}
    assert roles(viewer) == {shared: "viewer", public: "owner"}


def test_icon_is_saved_changed_and_reset(client, make_user):
    _, owner = make_user("asha@example.com", "Asha")

    res = client.post("/workspaces", headers=owner,
                      json={"name": "Birthday", "icon": "cake"})
    assert res.status_code == 200, res.text
    workspace = res.json()["workspace"]
    assert workspace["icon"] == "cake"

    path = f"/workspaces/{workspace['id']}"
    assert client.get(path, headers=owner).json()["icon"] == "cake"

    assert client.put(path, headers=owner, json={"icon": "rings"}).json()["workspace"]["icon"] == "rings"
    listed = client.get("/workspaces", headers=owner).json()["workspaces"]
    assert listed[0]["icon"] == "rings"

    # Changing the name leaves the icon alone; null goes back to the default
    assert client.put(path, headers=owner, json={"name": "Big birthday"}).json()["workspace"]["icon"] == "rings"
    assert client.put(path, headers=owner, json={"icon": None}).json()["workspace"]["icon"] is None


def test_unknown_icon_is_rejected(client, make_user):
    _, owner = make_user("asha@example.com", "Asha")

    res = client.post("/workspaces", headers=owner, json={"name": "Birthday", "icon": "skull"})

    assert res.status_code == 422
