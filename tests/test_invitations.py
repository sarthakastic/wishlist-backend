"""Inviting people to a wishlist, and the emails about it. Gmail is always faked."""
import smtplib
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.integrations import mailer
from app.models import WorkspaceInvitation

APP_PASSWORD = "abcdabcdabcdabcd"


class FakeGmail:
    def __init__(self):
        self.messages, self.logins, self.refuse, self.down, self.bad_login = [], [], set(), False, False

    def __call__(self, host, port, timeout, context):
        assert (host, port) == ("smtp.gmail.com", 465)
        assert context.check_hostname and timeout
        if self.down:
            raise TimeoutError("timed out")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def login(self, user, password):
        if self.bad_login:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials for wisho@gmail.com")
        self.logins.append((user, password))

    def send_message(self, message):
        if message["To"] in self.refuse:
            raise smtplib.SMTPRecipientsRefused({message["To"]: (550, b"no")})
        self.messages.append(message)


@pytest.fixture
def gmail(monkeypatch):
    fake = FakeGmail()
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", fake)
    monkeypatch.setattr(settings, "GMAIL_ADDRESS", "wisho@gmail.com")
    monkeypatch.setattr(settings, "GMAIL_APP_PASSWORD", APP_PASSWORD)
    return fake


@pytest.fixture
def people(make_user):
    _, owner = make_user("asha@example.com", "Asha Rao")
    make_user("ravi@example.com", "Ravi")
    make_user("meera@example.com", "Meera")
    return owner


def create(client, headers, name="Asha's birthday", emails=()):
    res = client.post("/workspaces", headers=headers, json={"name": name, "contributor_emails": list(emails)})
    assert res.status_code == 200, res.text
    return res.json()


def invite(client, headers, workspace_id, email="ravi@example.com", role="editor"):
    return client.post(
        f"/workspaces/{workspace_id}/contributors", headers=headers, json={"email": email, "role": role}
    )


def waiting(client, headers):
    return client.get("/invitations", headers=headers).json()["invitations"]


def answer(client, headers, invitation_id, how="accept"):
    return client.post(f"/invitations/{invitation_id}/{how}", headers=headers)


def sent_invites(client, headers, workspace_id):
    res = client.get(f"/workspaces/{workspace_id}/invitations", headers=headers)
    assert res.status_code == 200, res.text
    return {i["email"]: i["status"] for i in res.json()["invitations"]}


def members(client, headers, workspace_id):
    res = client.get(f"/workspaces/{workspace_id}", headers=headers)
    return {m["email"]: m["role"] for m in res.json()["contributors"]}


def parts(message):
    return (
        message.get_body(("plain",)).get_content(),
        message.get_body(("html",)).get_content()
    )


# --- Joining ---

def test_invited_person_has_no_access_until_they_accept(client, make_user):
    _, asha = make_user("asha@example.com", "Asha Rao")
    _, ravi = make_user("ravi@example.com", "Ravi")
    workspace_id = create(client, asha)["workspace"]["id"]
    res = invite(client, asha, workspace_id, role="viewer")
    assert res.status_code == 200 and res.json()["invitation"]["status"] == "pending"

    path = f"/workspaces/{workspace_id}"
    assert members(client, asha, workspace_id) == {"asha@example.com": "owner"}
    assert client.get(path, headers=ravi).status_code == 403
    assert client.get(f"{path}/items", headers=ravi).status_code == 403
    assert client.get("/workspaces", headers=ravi).json()["workspaces"] == []

    [invitation] = waiting(client, ravi)
    assert (invitation["workspace_name"], invitation["invited_by"], invitation["role"]) == (
        "Asha's birthday", "Asha Rao", "viewer"
    )
    res = answer(client, ravi, invitation["id"])
    assert res.json()["workspace_id"] == workspace_id
    assert members(client, asha, workspace_id) == {"asha@example.com": "owner", "ravi@example.com": "viewer"}
    assert client.get(path, headers=ravi).json()["your_role"] == "viewer"
    assert sent_invites(client, asha, workspace_id) == {} and waiting(client, ravi) == []
    # A second click changes nothing
    assert answer(client, ravi, invitation["id"]).status_code == 404
    assert invite(client, asha, workspace_id).status_code == 409


def test_someone_without_an_account_can_join_after_signing_up(client, make_user):
    _, asha = make_user("asha@example.com")
    make_user("ravi@example.com")
    workspace_id = create(client, asha, emails=["New.Person@example.com"])["workspace"]["id"]
    has_account = invite(client, asha, workspace_id).json()
    no_account = invite(client, asha, workspace_id, email="other@example.com").json()
    # The answer doesn't reveal who has an account
    assert {k: v for k, v in has_account["invitation"].items() if k in ("status", "role")} == {
        k: v for k, v in no_account["invitation"].items() if k in ("status", "role")}
    assert has_account.keys() == no_account.keys()
    assert sent_invites(client, asha, workspace_id)["new.person@example.com"] == "pending"

    _, person = make_user("new.person@example.com")
    answer(client, person, waiting(client, person)[0]["id"])
    assert members(client, asha, workspace_id)["new.person@example.com"] == "editor"


def test_declining(client, make_user):
    _, asha = make_user("asha@example.com")
    _, ravi = make_user("ravi@example.com")
    workspace_id = create(client, asha, emails=["ravi@example.com"])["workspace"]["id"]
    invitation_id = waiting(client, ravi)[0]["id"]
    assert answer(client, ravi, invitation_id, "decline").status_code == 200
    assert waiting(client, ravi) == []
    assert answer(client, ravi, invitation_id).status_code == 404
    assert sent_invites(client, asha, workspace_id) == {"ravi@example.com": "declined"}
    # Asking again brings it back, with the new role
    invite(client, asha, workspace_id, role="viewer")
    assert [i["role"] for i in waiting(client, ravi)] == ["viewer"]


def test_expired_and_cancelled_invites_cannot_be_used(client, make_user, db):
    _, asha = make_user("asha@example.com")
    _, ravi = make_user("ravi@example.com")
    workspace_id = create(client, asha, emails=["ravi@example.com"])["workspace"]["id"]
    invitation = db.query(WorkspaceInvitation).one()
    invitation.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert waiting(client, ravi) == []
    assert answer(client, ravi, invitation.id).status_code == 404
    assert sent_invites(client, asha, workspace_id) == {"ravi@example.com": "expired"}

    invite(client, asha, workspace_id)
    assert len(waiting(client, ravi)) == 1
    path = f"/workspaces/{workspace_id}/invitations/{invitation.id}"
    assert client.delete(path, headers=asha).status_code == 200
    assert client.delete(path, headers=asha).status_code == 404
    assert answer(client, ravi, invitation.id).status_code == 404
    assert list(members(client, asha, workspace_id)) == ["asha@example.com"]


def test_only_the_right_people_can_see_or_use_an_invite(client, make_user):
    _, asha = make_user("asha@example.com")
    _, ravi = make_user("ravi@example.com")
    _, mallory = make_user("mallory@example.com")
    _, editor = make_user("ed@example.com")
    workspace_id = create(client, asha, emails=["ravi@example.com", "ed@example.com"])["workspace"]["id"]
    answer(client, editor, waiting(client, editor)[0]["id"])
    invitation_id = waiting(client, ravi)[0]["id"]

    assert waiting(client, mallory) == []
    for how in ("accept", "decline"):
        assert answer(client, mallory, invitation_id, how).status_code == 404
        assert client.post(f"/invitations/{invitation_id}/{how}").status_code == 401
    # Editors and invited people can't manage invites
    for headers in (editor, ravi, mallory):
        path = f"/workspaces/{workspace_id}/invitations"
        assert client.get(path, headers=headers).status_code == 403
        assert client.delete(f"{path}/{invitation_id}", headers=headers).status_code == 403
        assert invite(client, headers, workspace_id, email="x@example.com").status_code == 403
    # Another wishlist's owner can't cancel it through their own wishlist
    other = create(client, mallory)["workspace"]["id"]
    assert client.delete(f"/workspaces/{other}/invitations/{invitation_id}", headers=mallory).status_code == 404
    assert len(waiting(client, ravi)) == 1


def test_deleting_a_wishlist_removes_its_invites(client, make_user):
    _, asha = make_user("asha@example.com")
    _, ravi = make_user("ravi@example.com")
    workspace_id = create(client, asha, emails=["ravi@example.com"])["workspace"]["id"]
    assert client.delete(f"/workspaces/{workspace_id}", headers=asha).status_code == 200
    assert waiting(client, ravi) == []


def test_invites_are_capped(client, make_user, monkeypatch):
    monkeypatch.setattr("app.services.invitation_service.MAX_PER_WORKSPACE", 2)
    _, asha = make_user("asha@example.com")
    workspace_id = create(client, asha, emails=["a@example.com", "b@example.com"])["workspace"]["id"]
    assert invite(client, asha, workspace_id, email="c@example.com").status_code == 409
    assert invite(client, asha, workspace_id, email="a@example.com").status_code == 200
    many = [f"p{i}@example.com" for i in range(21)]
    res = client.post("/workspaces", headers=asha, json={"name": "Big", "contributor_emails": many})
    assert res.status_code == 422


# --- Emails ---

@pytest.mark.parametrize("role, says", [("editor", "add and edit wishes"), ("viewer", "see the wishes")])
def test_invite_is_emailed(client, people, gmail, role, says):
    workspace_id = create(client, people)["workspace"]["id"]
    # No account needed
    res = invite(client, people, workspace_id, email="new@example.com", role=role)

    assert res.json()["email_status"] == "sent"
    [message] = gmail.messages
    assert message["To"] == "new@example.com"
    assert message["From"] == "Wisho <wisho@gmail.com>"
    assert message["Subject"] == 'Asha Rao invited you to "Asha\'s birthday" on Wisho'
    for body in parts(message):
        assert says in body
        assert f"{settings.FRONTEND_URL}/dashboard" in body
        assert "Sign in with Google as new@example.com" in body
        # The inviter's address isn't passed on
        assert "asha@example.com" not in body


def test_everyone_invited_at_creation_is_emailed_but_not_the_owner(client, people, gmail):
    body = create(client, people, emails=["ravi@example.com", "meera@example.com", "asha@example.com"])
    assert body["emails_failed"] == []
    assert sorted(m["To"] for m in gmail.messages) == ["meera@example.com", "ravi@example.com"]
    assert len(gmail.logins) == 1


@pytest.mark.parametrize("problem", ["down", "bad_login"])
def test_invited_even_when_gmail_fails(client, people, gmail, problem, caplog):
    setattr(gmail, problem, True)
    created = create(client, people, emails=["meera@example.com"])
    assert created["emails_failed"] == ["meera@example.com"]

    workspace_id = created["workspace"]["id"]
    res = invite(client, people, workspace_id)
    assert (res.status_code, res.json()["email_status"]) == (200, "failed")
    assert len(sent_invites(client, people, workspace_id)) == 2
    assert APP_PASSWORD not in caplog.text and "@" not in caplog.text
    # A failed email can be tried again the same day
    setattr(gmail, problem, False)
    assert invite(client, people, workspace_id).json()["email_status"] == "sent"


def test_one_refused_address_does_not_stop_the_rest(client, people, gmail):
    gmail.refuse = {"ravi@example.com"}
    body = create(client, people, emails=["ravi@example.com", "meera@example.com"])
    assert body["emails_failed"] == ["ravi@example.com"]
    assert [m["To"] for m in gmail.messages] == ["meera@example.com"]


def test_names_cannot_break_the_email(client, make_user, gmail):
    _, owner = make_user("mallory@example.com", "Mal\r\nBcc: all@example.com")
    workspace_id = create(client, owner, name='<img src=x onerror=1>\nX "hi" ' + "z" * 200)["workspace"]["id"]
    assert invite(client, owner, workspace_id).json()["email_status"] == "sent"

    [message] = gmail.messages
    assert message["Bcc"] is None
    assert "\n" not in message["Subject"] and len(message["Subject"]) < 200
    _, html = parts(message)
    assert "<img" not in html and "&lt;img" in html


def test_nothing_is_sent_when_not_set_up(client, people, monkeypatch):
    def never(*_args, **_kwargs):
        raise AssertionError("must not connect")

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", never)
    workspace_id = create(client, people)["workspace"]["id"]
    assert invite(client, people, workspace_id).json()["email_status"] == "skipped"


def test_same_address_is_emailed_once_a_day(client, people, gmail):
    workspace_id = create(client, people)["workspace"]["id"]
    invitation_id = invite(client, people, workspace_id).json()["invitation"]["id"]
    client.delete(f"/workspaces/{workspace_id}/invitations/{invitation_id}", headers=people)
    assert invite(client, people, workspace_id, email="RAVI@example.com").json()["email_status"] == "skipped"
    assert len(gmail.messages) == 1


def test_daily_limit_per_person(client, people, gmail):
    for batch in range(2):
        emails = [f"p{batch}-{i}@example.com" for i in range(15)]
        assert create(client, people, emails=emails)["emails_failed"] == []
    assert len(gmail.messages) == 20
