"""Test setup: a throwaway Postgres database per run, and a mocked Cashfree API.

No test talks to Cashfree: the provider gets an httpx MockTransport backed by respx.
"""
import base64
import hashlib
import hmac
import json
import os
import uuid

import psycopg

# Dummy credentials win over .env (load_dotenv never overrides existing variables)
os.environ["CASHFREE_ENV"] = "TEST"
os.environ["CASHFREE_PAYMENT_GATEWAY_TEST_APP_ID"] = "test_pg_app_id"
os.environ["CASHFREE_PAYMENT_GATEWAY_TEST_SECRET_KEY"] = "test_pg_secret"
os.environ["BACKEND_PUBLIC_URL"] = ""
# No test sends real email
os.environ["GMAIL_ADDRESS"] = ""
os.environ["GMAIL_APP_PASSWORD"] = ""

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

load_dotenv()

_base_url = make_url(os.environ["DATABASE_URL"])
TEST_DB_NAME = f"wisho_test_{uuid.uuid4().hex[:8]}"
_admin_dsn = _base_url.set(drivername="postgresql", database="postgres").render_as_string(
    hide_password=False
)

with psycopg.connect(_admin_dsn, autocommit=True) as conn:
    conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')

os.environ["DATABASE_URL"] = _base_url.set(database=TEST_DB_NAME).render_as_string(
    hide_password=False
)

import httpx  # noqa: E402
import pytest  # noqa: E402
import respx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.api.deps import get_payment_gateway  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.rate_limit import (  # noqa: E402
    invitation_email_limiter,
    invitation_email_repeat_limiter,
    invitation_email_site_limiter,
    contribution_create_limiter,
    link_preview_limiter,
    receiving_account_write_limiter,
)
from app.core.security import create_access_token  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.integrations.cashfree import (  # noqa: E402
    CashfreeClient,
    CashfreePaymentGateway,
)
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402

PG_BASE = "https://sandbox.cashfree.com/pg"
PG_SECRET = "test_pg_secret"
ADMIN_EMAIL = "admin@wisho.test"


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    with psycopg.connect(_admin_dsn, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')


@pytest.fixture(autouse=True)
def clean_state():
    yield
    tables = ", ".join(f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables))
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    receiving_account_write_limiter.reset()
    contribution_create_limiter.reset()
    link_preview_limiter.reset()
    invitation_email_limiter.reset()
    invitation_email_repeat_limiter.reset()
    invitation_email_site_limiter.reset()
    app.dependency_overrides.clear()


@pytest.fixture
def cashfree_pg():
    """respx router standing in for the Cashfree Payment Gateway sandbox."""
    router = respx.MockRouter(base_url=PG_BASE, assert_all_called=False)
    client = CashfreeClient(
        environment="TEST",
        client_id="test_pg_app_id",
        client_secret=PG_SECRET,
        api_version="2026-01-01",
        timeout=5,
        transport=httpx.MockTransport(router.handler)
    )
    gateway = CashfreePaymentGateway(client, vendor_schedule_id=2)
    app.dependency_overrides[get_payment_gateway] = lambda: gateway
    yield router
    gateway.close()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def make_user(db):
    def _make(email: str, name: str = "Test User"):
        user = User(google_id=f"g-{email}", name=name, email=email)
        db.add(user)
        db.commit()
        db.refresh(user)
        token = create_access_token({"email": email, "name": name})
        return user, {"Authorization": f"Bearer {token}"}

    return _make


@pytest.fixture
def admin(make_user, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", frozenset({ADMIN_EMAIL}))
    return make_user(ADMIN_EMAIL, "Admin User")


def sign_webhook(
    body: dict | bytes,
    timestamp: str = "1764150000",
    secret: str = PG_SECRET
) -> tuple[bytes, dict]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    digest = hmac.new(
        secret.encode(), timestamp.encode() + raw, hashlib.sha256
    ).digest()
    headers = {
        "x-webhook-signature": base64.b64encode(digest).decode(),
        "x-webhook-timestamp": timestamp,
        "content-type": "application/json",
    }
    return raw, headers
