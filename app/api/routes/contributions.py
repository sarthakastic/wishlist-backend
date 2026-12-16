from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_db_user,
    get_payment_gateway,
    limit_contribution_creates,
    require_payout_admin,
)
from app.db.session import get_db
from app.integrations.payment_gateway import PaymentGateway
from app.models import User
from app.schemas import ContributionCreate
from app.services import contribution_service

router = APIRouter(tags=["contributions"])


# Starts checkout: returns the payment_session_id for the Cashfree JS SDK, never keys
@router.post("/contributions", status_code=201)
def create_contribution(
    data: ContributionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(limit_contribution_creates),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    contribution = contribution_service.create_contribution(user, data, db, gateway)

    return {
        "message": "Contribution started",
        "contribution": contribution_service.serialize_contribution(contribution, user, db),
        "checkout": contribution_service.checkout_details(contribution, gateway)
    }


@router.get("/contributions/me")
def list_my_contributions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    contributions = contribution_service.list_my_contributions(user, db)

    return {
        "count": len(contributions),
        "contributions": [
            contribution_service.serialize_contribution(c, user, db) for c in contributions
        ]
    }


@router.get("/contributions/received")
def list_received_contributions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    contributions = contribution_service.list_received_contributions(user, db)

    return {
        "count": len(contributions),
        "contributions": [
            contribution_service.serialize_contribution(c, user, db) for c in contributions
        ]
    }


# Re-checks an unpaid contribution with Cashfree (the browser's result is never trusted)
@router.get("/contributions/{contribution_id}")
def get_contribution(
    contribution_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    contribution = contribution_service.get_contribution_for(contribution_id, user, db)
    contribution = contribution_service.sync_contribution(contribution, db, gateway)

    data = contribution_service.serialize_contribution(contribution, user, db)
    if user.id == contribution.contributor_id:
        data["checkout"] = contribution_service.checkout_details(contribution, gateway)

    return data


# Funding progress per wish + paid contributions, for anyone who can see the wishlist
@router.get("/workspaces/{workspace_id}/contributions")
def get_workspace_contributions(
    workspace_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    return contribution_service.workspace_contributions(workspace_id, user, db)


@router.post("/admin/contributions/reconcile")
def reconcile_contributions(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_payout_admin),
    gateway: PaymentGateway = Depends(get_payment_gateway)
):
    return contribution_service.reconcile_open(db, gateway)
