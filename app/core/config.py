import os
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

# Which settings to use. Local runs default to development (.env); production
# values (.env.production) are only loaded when asked for explicitly:
#   APP_ENV=production uvicorn app.main:app
# On Vercel there is no env file: variables come from the project dashboard.
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
if APP_ENV not in ("development", "production"):
    raise RuntimeError("APP_ENV must be 'development' or 'production'")
ENV_FILE = Path(__file__).resolve().parents[2] / (
    ".env.production" if APP_ENV == "production" else ".env"
)
load_dotenv(ENV_FILE)


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to .env (see .env.example)")
    return value


def _database_url() -> str:
    """Hosts hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the driver named."""
    url = _required("DATABASE_URL")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


class Settings:
    DATABASE_URL: str = _database_url()

    # Signing keys: the app refuses to start without them
    SECRET_KEY: str = _required("SECRET_KEY")
    JWT_SECRET_KEY: str = _required("JWT_SECRET_KEY")
    JWT_ALGORITHM: str = "HS256"
    # How long a sign-in lasts (JWT expiry and cookie lifetime); default 7 days
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "10080"))

    GOOGLE_CLIENT_ID: str | None = os.getenv("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET: str | None = os.getenv("GOOGLE_CLIENT_SECRET")
    GOOGLE_REDIRECT_URI: str | None = os.getenv("GOOGLE_REDIRECT_URI")

    # Browser frontend: allowed CORS origin and where login redirects to
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:3000")

    # Gmail account that sends Wisho's emails, with a Google app password (not the
    # account's own password; Google shows it with spaces). Unset: no emails are sent
    GMAIL_ADDRESS: str = os.getenv("GMAIL_ADDRESS", "").strip()
    GMAIL_APP_PASSWORD: str = "".join(os.getenv("GMAIL_APP_PASSWORD", "").split())

    # HttpOnly cookie that carries the JWT for browser clients
    AUTH_COOKIE_NAME: str = "wisho_access_token"
    # Set COOKIE_SECURE=true when served over HTTPS
    COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", "false").lower() == "true"

    # TEST (sandbox) or PROD: picks the Cashfree base URL and key pair
    APP_ENV: str = APP_ENV
    CASHFREE_ENV: str = os.getenv("CASHFREE_ENV", "TEST").upper()
    CASHFREE_TIMEOUT_SECONDS: float = float(os.getenv("CASHFREE_TIMEOUT_SECONDS", "15"))

    # Users (by email) allowed to run admin actions, e.g. reconciling contributions
    ADMIN_EMAILS: frozenset[str] = frozenset(
        email.strip().lower()
        for email in os.getenv("ADMIN_EMAILS", "").split(",")
        if email.strip()
    )

    # Cashfree Payment Gateway + Easy Split (contributions)
    CASHFREE_PG_TEST_APP_ID: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_TEST_APP_ID")
    CASHFREE_PG_TEST_SECRET_KEY: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_TEST_SECRET_KEY")
    CASHFREE_PG_PROD_APP_ID: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_PROD_APP_ID")
    CASHFREE_PG_PROD_SECRET_KEY: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_PROD_SECRET_KEY")
    CASHFREE_PG_API_VERSION: str = os.getenv("CASHFREE_PG_API_VERSION", "2026-01-01")

    # Easy Split settlement cycle for wishers. Must be enabled on the Cashfree account, or
    # vendor creation is rejected: 1 = T+1, 2 = T+2, 11 = weekly, 12 = monthly
    CASHFREE_VENDOR_SCHEDULE_ID: int = int(os.getenv("CASHFREE_VENDOR_SCHEDULE_ID") or "2")

    # Public HTTPS URL of this API. When set, each order asks Cashfree to send payment
    # webhooks to <BACKEND_PUBLIC_URL>/webhooks/cashfree/pg
    BACKEND_PUBLIC_URL: str | None = os.getenv("BACKEND_PUBLIC_URL") or None
    # Wisho's cut of each contribution (0 = the wisher's account gets the full amount;
    # Cashfree's gateway fee is then charged to Wisho's merchant balance)
    CONTRIBUTION_COMMISSION_PERCENT: Decimal = Decimal(
        os.getenv("CONTRIBUTION_COMMISSION_PERCENT", "0")
    )
    # Safety ceiling for a single contribution
    CONTRIBUTION_MAX_AMOUNT: Decimal = Decimal(os.getenv("CONTRIBUTION_MAX_AMOUNT", "100000"))
    # Reserving a wish to gift it in person: how long it lasts, and how many wishes one
    # gifter can hold on a single wishlist
    RESERVATION_DAYS: int = int(os.getenv("RESERVATION_DAYS", "30"))
    RESERVATION_MAX_PER_WISHLIST: int = int(os.getenv("RESERVATION_MAX_PER_WISHLIST", "3"))
    # How long a contributor has to finish paying before the order expires
    CONTRIBUTION_ORDER_TTL_MINUTES: int = int(os.getenv("CONTRIBUTION_ORDER_TTL_MINUTES", "30"))


settings = Settings()
