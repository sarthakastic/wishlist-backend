from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.api.deps import get_payment_gateway
from app.db.session import get_db
from app.integrations.payment_gateway import PaymentGateway
from app.services import webhook_service

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


# Contributions. Configure in Cashfree: Payment Gateway > Developers > Webhooks
# (or set BACKEND_PUBLIC_URL so each order carries this URL as notify_url)
@router.post("/cashfree/pg")
async def cashfree_payment_webhook(
    request: Request,
    db: Session = Depends(get_db),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    # The signature covers the exact raw bytes, so read them before any parsing
    raw_body = await request.body()
    headers = {key.lower(): value for key, value in request.headers.items()}

    return await run_in_threadpool(
        webhook_service.handle_payment_webhook, raw_body, headers, db, gateway
    )
