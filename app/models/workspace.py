from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.sql import func

from app.core.constants import WorkspaceRole, WorkspaceVisibility
from app.db.base import Base


class Workspace(Base):
    __tablename__ = "workspaces"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)

    visibility = Column(
        String(20),
        default=WorkspaceVisibility.PRIVATE,
        nullable=False
    )

    owner_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    # One of WishlistIcon (app/schemas/workspace.py); null shows a default picked by id
    icon = Column(String(20), nullable=True)

    created_at = Column(DateTime, server_default=func.now())


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            name="unique_workspace_member"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    workspace_id = Column(
        Integer,
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False
    )

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False
    )

    role = Column(String(20), default=WorkspaceRole.EDITOR, nullable=False)

    joined_at = Column(DateTime, server_default=func.now())


class WorkspaceInvitation(Base):
    """Someone asked to join a wishlist. They get access only once they accept, when this
    row is replaced by a WorkspaceMember. They may not have an account yet, so it's tied
    to an email address rather than a user."""
    __tablename__ = "workspace_invitations"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "email",
            name="unique_workspace_invitation"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    workspace_id = Column(
        Integer,
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False
    )

    # Always lowercase, like users.email
    email = Column(String(255), nullable=False, index=True)
    role = Column(String(20), nullable=False)

    sent_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    declined_at = Column(DateTime(timezone=True))
