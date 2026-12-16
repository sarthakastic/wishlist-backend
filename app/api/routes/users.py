from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, get_current_db_user
from app.models import User

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me")
def get_me(
    payload: dict = Depends(get_current_user),
    user: User = Depends(get_current_db_user)
):
    return {
        "message": "Authenticated successfully",
        # Token fields (sub, name, exp) are kept for existing clients
        "user": {
            **payload,
            "id": user.id,
            "email": user.email,
            "profile_picture": user.profile_picture,
            "created_at": user.created_at
        }
    }
