from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_db_user,
    get_payment_gateway,
    limit_receiving_account_writes,
)
from app.db.session import get_db
from app.integrations.payment_gateway import PaymentGateway
from app.models import User
from app.schemas import ReceivingAccountCreate
from app.services import receiving_account_service

router = APIRouter(prefix="/receiving-account", tags=["receiving account"])


def _onboarding_response(account, response: Response, message: str) -> dict:
    # 202 while the provider hasn't confirmed the registration yet
    if account.provider_status is None:
        response.status_code = 202
        message = "Details submitted; waiting for the payment provider"

    return {
        "message": message,
        "account": receiving_account_service.serialize_receiving_account(account)
    }


# Wisher's KYC + bank/UPI details, registered as a Cashfree Easy Split vendor
@router.post("/me", status_code=201)
def create_my_receiving_account(
    data: ReceivingAccountCreate,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(limit_receiving_account_writes),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    account = receiving_account_service.create_receiving_account(user, data, db, gateway)

    return _onboarding_response(account, response, "Receiving account submitted")


@router.get("/me")
def get_my_receiving_account(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    account = receiving_account_service.get_my_account(user, db)

    return receiving_account_service.serialize_receiving_account(account)


@router.post("/me/refresh")
def refresh_my_receiving_account(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    account = receiving_account_service.get_my_account(user, db)
    account = receiving_account_service.refresh_receiving_account(account, db, gateway)

    return receiving_account_service.serialize_receiving_account(account)


@router.put("/me", status_code=201)
def replace_my_receiving_account(
    data: ReceivingAccountCreate,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(limit_receiving_account_writes),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    account = receiving_account_service.replace_receiving_account(user, data, db, gateway)

    return _onboarding_response(account, response, "Receiving account replaced")


@router.delete("/me")
def remove_my_receiving_account(
    db: Session = Depends(get_db),
    user: User = Depends(limit_receiving_account_writes)
):
    account = receiving_account_service.get_my_account(user, db)
    receiving_account_service.remove_receiving_account(account, db)

    return {
        "message": "Receiving account removed",
        "account_id": account.id
    }
