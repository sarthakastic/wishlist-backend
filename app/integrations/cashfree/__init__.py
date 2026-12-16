from pathlib import Path

from app.core.config import settings
from app.integrations.cashfree.client import CashfreeClient
from app.integrations.cashfree.gateway import PG_BASE_URLS, CashfreePaymentGateway
from app.integrations.cashfree.provider import CashfreePayoutProvider
from app.integrations.payout_provider import ProviderNotConfigured


def build_cashfree_provider() -> CashfreePayoutProvider:
    environment = settings.CASHFREE_ENV
    if environment == "PROD":
        client_id = settings.CASHFREE_PROD_CLIENT_ID
        client_secret = settings.CASHFREE_PROD_CLIENT_SECRET
    else:
        client_id = settings.CASHFREE_TEST_CLIENT_ID
        client_secret = settings.CASHFREE_TEST_CLIENT_SECRET

    if not client_id or not client_secret:
        raise ProviderNotConfigured(
            f"Cashfree {environment} credentials are not configured"
        )

    public_key = None
    if settings.CASHFREE_PUBLIC_KEY_PATH:
        public_key = Path(settings.CASHFREE_PUBLIC_KEY_PATH).read_bytes()

    client = CashfreeClient(
        environment=environment,
        client_id=client_id,
        client_secret=client_secret,
        api_version=settings.CASHFREE_API_VERSION,
        timeout=settings.CASHFREE_TIMEOUT_SECONDS,
        public_key_pem=public_key
    )
    return CashfreePayoutProvider(client)


def build_cashfree_gateway() -> CashfreePaymentGateway:
    environment = settings.CASHFREE_ENV
    if environment == "PROD":
        app_id = settings.CASHFREE_PG_PROD_APP_ID
        secret_key = settings.CASHFREE_PG_PROD_SECRET_KEY
    else:
        app_id = settings.CASHFREE_PG_TEST_APP_ID
        secret_key = settings.CASHFREE_PG_TEST_SECRET_KEY

    if not app_id or not secret_key:
        raise ProviderNotConfigured(
            f"Cashfree Payment Gateway {environment} credentials are not configured"
        )

    client = CashfreeClient(
        environment=environment,
        client_id=app_id,
        client_secret=secret_key,
        api_version=settings.CASHFREE_PG_API_VERSION,
        timeout=settings.CASHFREE_TIMEOUT_SECONDS,
        base_urls=PG_BASE_URLS
    )
    return CashfreePaymentGateway(client)


__all__ = [
    "build_cashfree_provider",
    "build_cashfree_gateway",
    "CashfreeClient",
    "CashfreePayoutProvider",
    "CashfreePaymentGateway",
]
