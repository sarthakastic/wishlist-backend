from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_payout_provider, require_payout_admin
from app.db.session import get_db
from app.integrations.payout_provider import PayoutProvider
from app.models import User
from app.schemas import AllocationCreate, PayoutCreate, PayoutRetry
from app.services import allocation_service, beneficiary_service, payout_service

# Everything here moves or assigns money, so every route needs a payout admin
router = APIRouter(
    prefix="/admin",
    tags=["admin: payouts"],
    dependencies=[Depends(require_payout_admin)]
)

PayoutStatusFilter = Literal["INITIATED", "PENDING", "SUCCESS", "FAILED", "REVERSED"]


@router.post("/allocations", status_code=201)
def create_allocation(
    data: AllocationCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_payout_admin)
):
    allocation = allocation_service.create_allocation(data, admin, db)

    return {
        "message": "Allocation created",
        "allocation": allocation_service.serialize_allocation(allocation)
    }


@router.get("/allocations/{allocation_id}")
def get_allocation(allocation_id: int, db: Session = Depends(get_db)):
    allocation = allocation_service.get_allocation(allocation_id, db)

    return allocation_service.serialize_allocation(allocation)


@router.get("/beneficiaries/{beneficiary_id}")
def get_beneficiary(beneficiary_id: int, db: Session = Depends(get_db)):
    beneficiary = beneficiary_service.get_beneficiary_by_id(beneficiary_id, db)

    return beneficiary_service.serialize_beneficiary(beneficiary)


@router.post("/beneficiaries/{beneficiary_id}/refresh")
def refresh_beneficiary(
    beneficiary_id: int,
    db: Session = Depends(get_db),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    beneficiary = beneficiary_service.get_beneficiary_by_id(beneficiary_id, db)
    beneficiary = beneficiary_service.refresh_beneficiary(beneficiary, db, provider)

    return beneficiary_service.serialize_beneficiary(beneficiary)


@router.post("/payouts", status_code=201)
def create_payout(
    data: PayoutCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_payout_admin),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    payout = payout_service.initiate_payout(
        data.allocation_line_id,
        data.transfer_mode,
        data.remarks,
        admin,
        db,
        provider
    )

    return {
        "message": "Payout submitted",
        "payout": payout_service.serialize_payout(payout)
    }


@router.get("/payouts")
def list_payouts(
    status: PayoutStatusFilter | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db)
):
    total, payouts = payout_service.list_payouts(db, status, limit, offset)

    return {
        "count": total,
        "payouts": [payout_service.serialize_payout(payout) for payout in payouts]
    }


# Declared before /payouts/{payout_id} routes so "reconcile" isn't read as an id
@router.post("/payouts/reconcile")
def reconcile_payouts(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    return payout_service.reconcile_pending(db, provider, limit)


@router.get("/payouts/{payout_id}")
def get_payout(payout_id: str, db: Session = Depends(get_db)):
    payout = payout_service.get_payout(payout_id, db)

    return payout_service.serialize_payout(payout)


@router.post("/payouts/{payout_id}/refresh")
def refresh_payout(
    payout_id: str,
    db: Session = Depends(get_db),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    payout = payout_service.get_payout(payout_id, db)
    payout = payout_service.refresh_payout(payout, db, provider)

    return payout_service.serialize_payout(payout)


@router.post("/payouts/{payout_id}/retry", status_code=201)
def retry_payout(
    payout_id: str,
    data: PayoutRetry | None = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_payout_admin),
    provider: PayoutProvider = Depends(get_payout_provider)
):
    payout = payout_service.get_payout(payout_id, db)
    new_payout = payout_service.retry_payout(
        payout,
        data.transfer_mode if data else None,
        admin,
        db,
        provider
    )

    return {
        "message": "Payout retried",
        "payout": payout_service.serialize_payout(new_payout)
    }
