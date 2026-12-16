from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.api.deps import get_payment_gateway, get_payout_provider
from app.db.session import get_db
from app.integrations.payment_gateway import PaymentGateway
from app.integrations.payout_provider import PayoutProvider
from app.services import webhook_service

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


# Configure in Cashfree: Payouts > Developers > Webhooks, version V2
@router.post("/cashfree/payouts")
async def cashfree_payout_webhook(
    request: Request,
    db: Session = Depends(get_db),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    # The signature covers the exact raw bytes, so read them before any parsing
    raw_body = await request.body()
    headers = {key.lower(): value for key, value in request.headers.items()}

    return await run_in_threadpool(
        webhook_service.handle_payout_webhook, raw_body, headers, db, provider
    )


# Contributions. Configure in Cashfree: Payment Gateway > Developers > Webhooks
# (or set BACKEND_PUBLIC_URL so each order carries this URL as notify_url)
@router.post("/cashfree/pg")
async def cashfree_payment_webhook(
    request: Request,
    db: Session = Depends(get_db),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    raw_body = await request.body()
    headers = {key.lower(): value for key, value in request.headers.items()}

    return await run_in_threadpool(
        webhook_service.handle_payment_webhook, raw_body, headers, db, gateway
    )
