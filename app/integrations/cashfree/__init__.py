from app.core.config import settings
from app.integrations.cashfree.client import CashfreeClient
from app.integrations.cashfree.gateway import CashfreePaymentGateway
from app.integrations.payment_gateway import ProviderNotConfigured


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
        timeout=settings.CASHFREE_TIMEOUT_SECONDS
    )
    return CashfreePaymentGateway(
        client, vendor_schedule_id=settings.CASHFREE_VENDOR_SCHEDULE_ID
    )


__all__ = [
    "build_cashfree_gateway",
    "CashfreeClient",
    "CashfreePaymentGateway",
]
