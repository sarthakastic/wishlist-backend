from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_db_user
from app.db.session import get_db
from app.models import User
from app.services import invitation_service

# The invited person's side. The owner's side is under /workspaces/{id}
router = APIRouter(prefix="/invitations", tags=["invitations"])


@router.get("")
def get_my_invitations(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    invitations = invitation_service.list_for_user(user, db)

    return {"count": len(invitations), "invitations": invitations}


@router.post("/{invitation_id}/accept")
def accept_invitation(
    invitation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    return {
        "message": "Invitation accepted",
        "workspace_id": invitation_service.accept(invitation_id, user, db)
    }


@router.post("/{invitation_id}/decline")
def decline_invitation(
    invitation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    invitation_service.decline(invitation_id, user, db)

    return {"message": "Invitation declined"}
