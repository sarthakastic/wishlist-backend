from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_db_user,
    get_payout_provider,
    limit_beneficiary_writes,
)
from app.db.session import get_db
from app.integrations.payout_provider import PayoutProvider
from app.models import User
from app.schemas import BeneficiaryCreate
from app.services import beneficiary_service

router = APIRouter(prefix="/beneficiaries", tags=["beneficiaries"])


def _onboarding_response(beneficiary, response: Response, message: str) -> dict:
    # 202 while the provider hasn't confirmed the registration yet
    if beneficiary.provider_status is None:
        response.status_code = 202
        message = "Payout account submitted; waiting for the payment provider"

    return {
        "message": message,
        "beneficiary": beneficiary_service.serialize_beneficiary(beneficiary)
    }


@router.post("/me", status_code=201)
def create_my_beneficiary(
    data: BeneficiaryCreate,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(limit_beneficiary_writes),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    beneficiary = beneficiary_service.create_beneficiary(user, data, db, provider)

    return _onboarding_response(beneficiary, response, "Payout account added")


@router.get("/me")
def get_my_beneficiary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    beneficiary = beneficiary_service.get_my_beneficiary(user, db)

    return beneficiary_service.serialize_beneficiary(beneficiary)


@router.post("/me/refresh")
def refresh_my_beneficiary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    beneficiary = beneficiary_service.get_my_beneficiary(user, db)
    beneficiary = beneficiary_service.refresh_beneficiary(beneficiary, db, provider)

    return beneficiary_service.serialize_beneficiary(beneficiary)


@router.put("/me", status_code=201)
def replace_my_beneficiary(
    data: BeneficiaryCreate,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(limit_beneficiary_writes),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    beneficiary = beneficiary_service.replace_beneficiary(user, data, db, provider)

    return _onboarding_response(beneficiary, response, "Payout account replaced")


@router.delete("/me")
def remove_my_beneficiary(
    db: Session = Depends(get_db),
    user: User = Depends(limit_beneficiary_writes),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    beneficiary = beneficiary_service.get_my_beneficiary(user, db)
    beneficiary_service.remove_beneficiary(beneficiary, db, provider)

    return {
        "message": "Payout account removed",
        "beneficiary_id": beneficiary.id
    }
