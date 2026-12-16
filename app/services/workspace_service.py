from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.constants import WorkspaceRole, WorkspaceVisibility
from app.models import User, Workspace, WorkspaceMember
from app.schemas import WorkspaceCreate


def get_workspace_membership(
    workspace_id: int,
    user_id: int,
    db: Session
):
    return db.query(WorkspaceMember).filter(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user_id
    ).first()


def check_workspace_permission(
    workspace_id: int,
    user: User,
    db: Session,
    allowed_roles: list[str],
    allow_public_view: bool = False
):
    workspace = db.query(Workspace).filter(
        Workspace.id == workspace_id
    ).first()

    if not workspace:
        raise HTTPException(
            status_code=404,
            detail="Workspace not found"
        )

    membership = get_workspace_membership(
        workspace_id,
        user.id,
        db
    )

    if membership and membership.role in allowed_roles:
        return workspace, membership

    if (
        allow_public_view
        and workspace.visibility == WorkspaceVisibility.PUBLIC
        and WorkspaceRole.VIEWER in allowed_roles
    ):
        return workspace, None

    raise HTTPException(
        status_code=403,
        detail="You don't have permission to access this workspace"
    )


def create_workspace(
    workspace_data: WorkspaceCreate,
    owner: User,
    db: Session
) -> Workspace:
    try:
        workspace = Workspace(
            name=workspace_data.name,
            visibility=workspace_data.visibility,
            icon=workspace_data.icon,
            owner_id=owner.id
        )

        db.add(workspace)
        db.flush()

        # Add owner
        db.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                user_id=owner.id,
                role=WorkspaceRole.OWNER
            )
        )

        # Find contributors
        emails = list(set(
            str(email).lower()
            for email in workspace_data.contributor_emails
        ))

        contributors = db.query(User).filter(
            User.email.in_(emails)
        ).all() if emails else []

        contributor_map = {
            contributor.email.lower(): contributor
            for contributor in contributors
        }

        missing_emails = [
            email for email in emails
            if email not in contributor_map
        ]

        if missing_emails:
            raise HTTPException(
                status_code=404,
                detail=f"Users not found: {missing_emails}"
            )

        for email in emails:
            contributor = contributor_map[email]

            if contributor.id == owner.id:
                continue

            db.add(
                WorkspaceMember(
                    workspace_id=workspace.id,
                    user_id=contributor.id,
                    role=WorkspaceRole.EDITOR
                )
            )

        db.commit()
        db.refresh(workspace)

        return workspace

    except Exception:
        db.rollback()
        raise


def list_accessible_workspaces(user: User, db: Session) -> list[Workspace]:
    return (
        db.query(Workspace)
        .outerjoin(
            WorkspaceMember,
            Workspace.id == WorkspaceMember.workspace_id
        )
        .filter(
            or_(
                Workspace.owner_id == user.id,
                WorkspaceMember.user_id == user.id,
                Workspace.visibility == WorkspaceVisibility.PUBLIC
            )
        )
        .distinct()
        .all()
    )


def list_user_roles(user: User, db: Session) -> dict[int, str]:
    """The user's role in each workspace they belong to, keyed by workspace id."""
    rows = db.query(WorkspaceMember.workspace_id, WorkspaceMember.role).filter(
        WorkspaceMember.user_id == user.id
    )
    return {workspace_id: role for workspace_id, role in rows}


def list_workspace_members(workspace_id: int, db: Session):
    return (
        db.query(WorkspaceMember, User)
        .join(User, WorkspaceMember.user_id == User.id)
        .filter(WorkspaceMember.workspace_id == workspace_id)
        .all()
    )
