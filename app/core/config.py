import os
from decimal import Decimal

from dotenv import load_dotenv

load_dotenv()


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to .env (see .env.example)")
    return value


class Settings:
    DATABASE_URL: str = _required("DATABASE_URL")

    SECRET_KEY: str | None = os.getenv("SECRET_KEY")

    JWT_SECRET_KEY: str | None = os.getenv("JWT_SECRET_KEY")
    JWT_ALGORITHM: str = "HS256"
    # How long a sign-in lasts (JWT expiry and cookie lifetime); default 7 days
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "10080"))

    GOOGLE_CLIENT_ID: str | None = os.getenv("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET: str | None = os.getenv("GOOGLE_CLIENT_SECRET")
    GOOGLE_REDIRECT_URI: str | None = os.getenv("GOOGLE_REDIRECT_URI")

    # Browser frontend: allowed CORS origin and where login redirects to
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:3000")

    # HttpOnly cookie that carries the JWT for browser clients
    AUTH_COOKIE_NAME: str = "wisho_access_token"
    # Set COOKIE_SECURE=true when served over HTTPS
    COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", "false").lower() == "true"

    # Cashfree Payouts V2. CASHFREE_ENV (TEST or PROD) picks the base URL and credential pair.
    # CASHFREE_PAYOUT_* names win; the original CASHFREE_* names still work
    CASHFREE_ENV: str = os.getenv("CASHFREE_ENV", "TEST").upper()
    CASHFREE_TEST_CLIENT_ID: str | None = (
        os.getenv("CASHFREE_PAYOUT_TEST_CLIENT_ID") or os.getenv("CASHFREE_TEST_CLIENT_ID")
    )
    CASHFREE_TEST_CLIENT_SECRET: str | None = (
        os.getenv("CASHFREE_PAYOUT_TEST_CLIENT_SECRET") or os.getenv("CASHFREE_TEST_CLIENT_SECRET")
    )
    CASHFREE_PROD_CLIENT_ID: str | None = (
        os.getenv("CASHFREE_PAYOUT_PROD_CLIENT_ID") or os.getenv("CASHFREE_PROD_CLIENT_ID")
    )
    CASHFREE_PROD_CLIENT_SECRET: str | None = (
        os.getenv("CASHFREE_PAYOUT_PROD_CLIENT_SECRET") or os.getenv("CASHFREE_PROD_CLIENT_SECRET")
    )
    CASHFREE_API_VERSION: str = os.getenv("CASHFREE_API_VERSION", "2024-01-01")
    CASHFREE_TIMEOUT_SECONDS: float = float(os.getenv("CASHFREE_TIMEOUT_SECONDS", "15"))
    # Optional: sends x-cf-signature for servers whose IP is not whitelisted
    CASHFREE_PUBLIC_KEY_PATH: str | None = os.getenv("CASHFREE_PUBLIC_KEY_PATH") or None

    # Users (by email) allowed to create allocations and trigger payouts
    PAYOUT_ADMIN_EMAILS: frozenset[str] = frozenset(
        email.strip().lower()
        for email in os.getenv("PAYOUT_ADMIN_EMAILS", "").split(",")
        if email.strip()
    )
    # Default platform commission for weight-based allocations
    PLATFORM_COMMISSION_PERCENT: Decimal = Decimal(
        os.getenv("PLATFORM_COMMISSION_PERCENT", "10")
    )
    # Safety ceiling for a single payout
    PAYOUT_MAX_AMOUNT: Decimal = Decimal(os.getenv("PAYOUT_MAX_AMOUNT", "100000"))

    # Cashfree Payment Gateway + Easy Split (contributions). Separate keys from Payouts;
    # CASHFREE_ENV picks the pair here too
    CASHFREE_PG_TEST_APP_ID: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_TEST_APP_ID")
    CASHFREE_PG_TEST_SECRET_KEY: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_TEST_SECRET_KEY")
    CASHFREE_PG_PROD_APP_ID: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_PROD_APP_ID")
    CASHFREE_PG_PROD_SECRET_KEY: str | None = os.getenv("CASHFREE_PAYMENT_GATEWAY_PROD_SECRET_KEY")
    CASHFREE_PG_API_VERSION: str = os.getenv("CASHFREE_PG_API_VERSION", "2026-01-01")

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
    # How long a contributor has to finish paying before the order expires
    CONTRIBUTION_ORDER_TTL_MINUTES: int = int(os.getenv("CONTRIBUTION_ORDER_TTL_MINUTES", "30"))


settings = Settings()
