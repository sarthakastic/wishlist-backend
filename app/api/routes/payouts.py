from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_db_user
from app.db.session import get_db
from app.models import User
from app.services import payout_service

router = APIRouter(prefix="/payouts", tags=["payouts"])


# Payouts the signed-in user has received
@router.get("/me")
def get_my_payouts(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    total, payouts = payout_service.list_user_payouts(user, db, limit, offset)

    return {
        "count": total,
        "payouts": [
            payout_service.serialize_payout(payout, for_admin=False)
            for payout in payouts
        ]
    }
