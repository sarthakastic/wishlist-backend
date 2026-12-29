"""Inviting people to a wishlist. Nobody is a member until they accept."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import User, Workspace, WorkspaceInvitation, WorkspaceMember

INVITATION_DAYS = 30
# Invitations one wishlist can have open, so it can't be used to mail lots of strangers
MAX_PER_WORKSPACE = 50


def _status(invitation: WorkspaceInvitation) -> str:
    if invitation.declined_at:
        return "declined"
    if invitation.expires_at <= datetime.now(timezone.utc):
        return "expired"
    return "pending"


def serialize(invitation: WorkspaceInvitation) -> dict:
    """For the wishlist's owner."""
    return {
        "id": invitation.id,
        "email": invitation.email,
        "role": invitation.role,
        "status": _status(invitation),
        "sent_at": invitation.sent_at,
        "expires_at": invitation.expires_at
    }


def invite(workspace_id: int, email: str, role: str, db: Session) -> WorkspaceInvitation:
    """Creates the invitation, or renews the one this address already has.

    The answer is the same whether or not the address has an account. The caller commits.
    """
    email = email.lower()
    member = (
        db.query(WorkspaceMember.id)
        .join(User, User.id == WorkspaceMember.user_id)
        .filter(WorkspaceMember.workspace_id == workspace_id, User.email == email)
        .first()
    )
    if member:
        raise HTTPException(status_code=409, detail="They're already on this wishlist")

    others = db.query(WorkspaceInvitation).filter(
        WorkspaceInvitation.workspace_id == workspace_id,
        WorkspaceInvitation.email != email
    ).count()
    if others >= MAX_PER_WORKSPACE:
        raise HTTPException(
            status_code=409,
            detail="This wishlist has too many open invites. Cancel some first."
        )

    now = datetime.now(timezone.utc)
    values = {
        "role": role,
        "sent_at": now,
        "expires_at": now + timedelta(days=INVITATION_DAYS),
        "declined_at": None
    }
    invitation_id = db.execute(
        insert(WorkspaceInvitation)
        .values(workspace_id=workspace_id, email=email, **values)
        .on_conflict_do_update(constraint="unique_workspace_invitation", set_=values)
        .returning(WorkspaceInvitation.id)
    ).scalar_one()
    return db.get(WorkspaceInvitation, invitation_id, populate_existing=True)


def list_for_workspace(workspace_id: int, db: Session) -> list[WorkspaceInvitation]:
    return (
        db.query(WorkspaceInvitation)
        .filter(WorkspaceInvitation.workspace_id == workspace_id)
        .order_by(WorkspaceInvitation.id)
        .all()
    )


def cancel(workspace_id: int, invitation_id: int, db: Session) -> None:
    deleted = db.query(WorkspaceInvitation).filter(
        WorkspaceInvitation.id == invitation_id,
        WorkspaceInvitation.workspace_id == workspace_id
    ).delete()
    db.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Invitation not found")


def _open_for(user: User, db: Session):
    return db.query(WorkspaceInvitation).filter(
        WorkspaceInvitation.email == user.email.lower(),
        WorkspaceInvitation.declined_at.is_(None),
        WorkspaceInvitation.expires_at > datetime.now(timezone.utc)
    )


def list_for_user(user: User, db: Session) -> list[dict]:
    """Invitations waiting for this person's answer."""
    rows = (
        _open_for(user, db)
        .join(Workspace, Workspace.id == WorkspaceInvitation.workspace_id)
        .outerjoin(User, User.id == Workspace.owner_id)
        .with_entities(WorkspaceInvitation, Workspace.name, User.name)
        .order_by(WorkspaceInvitation.sent_at.desc())
    )
    return [
        {
            "id": invitation.id,
            "workspace_name": workspace_name,
            "invited_by": owner_name,
            "role": invitation.role,
            "expires_at": invitation.expires_at
        }
        for invitation, workspace_name, owner_name in rows
    ]


def _take(invitation_id: int, user: User, db: Session) -> WorkspaceInvitation:
    # Locked, so a double click or a cancel at the same moment can't both win
    invitation = (
        _open_for(user, db)
        .filter(WorkspaceInvitation.id == invitation_id)
        .with_for_update()
        .first()
    )
    # The same answer for someone else's invitation
    if not invitation:
        raise HTTPException(
            status_code=404,
            detail="This invite is no longer available"
        )
    return invitation


def accept(invitation_id: int, user: User, db: Session) -> int:
    """Joins the wishlist; returns its id."""
    invitation = _take(invitation_id, user, db)
    workspace_id = invitation.workspace_id
    db.execute(
        insert(WorkspaceMember)
        .values(workspace_id=workspace_id, user_id=user.id, role=invitation.role)
        .on_conflict_do_nothing(constraint="unique_workspace_member")
    )
    db.delete(invitation)
    db.commit()
    return workspace_id


def decline(invitation_id: int, user: User, db: Session) -> None:
    _take(invitation_id, user, db).declined_at = datetime.now(timezone.utc)
    db.commit()
