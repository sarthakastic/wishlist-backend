from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_db_user
from app.core.constants import WorkspaceRole
from app.db.session import get_db
from app.models import User
from app.schemas import WorkspaceCreate, WorkspaceUpdate, ContributorAdd
from app.services import invitation_email_service, invitation_service, workspace_service

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.post("")
def create_workspace(
    workspace_data: WorkspaceCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace = workspace_service.create_workspace(workspace_data, user, db)
    invitations = invitation_service.list_for_workspace(workspace.id, db)
    emails = invitation_email_service.send_invitations(workspace, user, invitations)

    return {
        "message": "Workspace created successfully",
        # People who are invited but couldn't be told by email
        "emails_failed": [
            invitation.email
            for invitation, status in zip(invitations, emails) if status == "failed"
        ],
        "workspace": {
            "id": workspace.id,
            "name": workspace.name,
            "visibility": workspace.visibility,
            "icon": workspace.icon,
            "owner_id": workspace.owner_id
        }
    }


@router.get("")
def get_workspaces(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspaces = workspace_service.list_accessible_workspaces(user, db)
    roles = workspace_service.list_user_roles(user, db)

    return {
        "count": len(workspaces),
        "workspaces": [
            {
                "id": workspace.id,
                "name": workspace.name,
                "visibility": workspace.visibility,
                "icon": workspace.icon,
                "owner_id": workspace.owner_id,
                "created_at": workspace.created_at,
                # None: not a member, visible only because it's public
                "your_role": (
                    WorkspaceRole.OWNER
                    if workspace.owner_id == user.id
                    else roles.get(workspace.id)
                )
            }
            for workspace in workspaces
        ]
    }


@router.get("/{workspace_id}")
def get_workspace(
    workspace_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace, membership = workspace_service.check_workspace_permission(
        workspace_id=workspace_id,
        user=user,
        db=db,
        allowed_roles=[
            WorkspaceRole.OWNER,
            WorkspaceRole.EDITOR,
            WorkspaceRole.VIEWER
        ],
        allow_public_view=True
    )

    members = workspace_service.list_workspace_members(workspace_id, db)

    return {
        "id": workspace.id,
        "name": workspace.name,
        "visibility": workspace.visibility,
        "icon": workspace.icon,
        "owner_id": workspace.owner_id,
        "created_at": workspace.created_at,
        "your_role": membership.role if membership else None,
        "contributors": [
            {
                "user_id": member.user_id,
                "name": member_user.name,
                "email": member_user.email,
                "role": member.role
            }
            for member, member_user in members
        ]
    }


@router.put("/{workspace_id}")
def update_workspace(
    workspace_id: int,
    workspace_data: WorkspaceUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=[WorkspaceRole.OWNER, WorkspaceRole.EDITOR]
    )

    update_data = workspace_data.model_dump(exclude_unset=True)

    for key, value in update_data.items():
        setattr(workspace, key, value)

    db.commit()
    db.refresh(workspace)

    return {
        "message": "Workspace updated successfully",
        "workspace": {
            "id": workspace.id,
            "name": workspace.name,
            "visibility": workspace.visibility,
            "icon": workspace.icon,
            "owner_id": workspace.owner_id
        }
    }


@router.delete("/{workspace_id}")
def delete_workspace(
    workspace_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=[WorkspaceRole.OWNER]
    )

    db.delete(workspace)
    db.commit()

    return {
        "message": "Workspace deleted successfully",
        "workspace_id": workspace_id
    }


# Invites someone; they join once they accept (see routes/invitations.py). Inviting an
# address again renews its invitation.
@router.post("/{workspace_id}/contributors")
def invite_contributor(
    workspace_id: int,
    contributor_data: ContributorAdd,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=[WorkspaceRole.OWNER]
    )

    invitation = invitation_service.invite(
        workspace_id, str(contributor_data.email), contributor_data.role, db
    )
    db.commit()
    [email_status] = invitation_email_service.send_invitations(workspace, user, [invitation])

    return {
        "message": "Invitation created",
        "email_status": email_status,
        "invitation": invitation_service.serialize(invitation)
    }


@router.get("/{workspace_id}/invitations")
def get_invitations(
    workspace_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=[WorkspaceRole.OWNER]
    )
    invitations = invitation_service.list_for_workspace(workspace_id, db)

    return {
        "count": len(invitations),
        "invitations": [invitation_service.serialize(i) for i in invitations]
    }


@router.delete("/{workspace_id}/invitations/{invitation_id}")
def cancel_invitation(
    workspace_id: int,
    invitation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=[WorkspaceRole.OWNER]
    )
    invitation_service.cancel(workspace_id, invitation_id, db)

    return {"message": "Invitation cancelled"}


@router.delete("/{workspace_id}/contributors/{user_id}")
def remove_contributor(
    workspace_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=[WorkspaceRole.OWNER]
    )

    if user_id == workspace.owner_id:
        raise HTTPException(
            status_code=400,
            detail="Workspace owner cannot be removed"
        )

    membership = workspace_service.get_workspace_membership(
        workspace_id,
        user_id,
        db
    )

    if not membership:
        raise HTTPException(
            status_code=404,
            detail="Contributor not found in this workspace"
        )

    db.delete(membership)
    db.commit()

    return {
        "message": "Contributor removed successfully"
    }
