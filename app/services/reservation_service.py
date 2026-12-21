"""Reserving a wish: a gifter promises to give it in person instead of paying online.

While a reservation is active, nobody can contribute money to the wish. It can only be
made on a wish no one has paid towards (or is paying towards), expires after
RESERVATION_DAYS, and can be released early by the gifter or the wishlist owner.
"""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import ItemStatus, WorkspaceRole
from app.models import Item, User
from app.services import contribution_service, item_service, workspace_service

READ_ROLES = [WorkspaceRole.OWNER, WorkspaceRole.EDITOR, WorkspaceRole.VIEWER]


def _locked_item(workspace_id: int, item_id: int, db: Session) -> Item:
    # Row lock: a reservation and a checkout on the same wish can't both win
    item = db.query(Item).filter(
        Item.id == item_id,
        Item.workspace_id == workspace_id
    ).with_for_update().first()
    if not item:
        raise HTTPException(status_code=404, detail="Wish not found")
    return item


def reserve(workspace_id: int, item_id: int, user: User, db: Session) -> Item:
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id, user, db, allowed_roles=READ_ROLES, allow_public_view=True
    )
    item = _locked_item(workspace_id, item_id, db)

    if workspace.owner_id == user.id:
        raise HTTPException(status_code=400, detail="You can't reserve your own wish")
    if item.status != ItemStatus.PENDING:
        raise HTTPException(status_code=409, detail="This wish is already fulfilled")
    if item_service.reservation_active(item):
        if item.reserved_by_id == user.id:
            db.rollback()
            return item
        raise HTTPException(
            status_code=409,
            detail="Someone is already gifting this wish in person"
        )

    funding = contribution_service.funding_by_item([item.id], db)[item.id]
    if funding["raised"] > 0 or funding["held"] > 0:
        raise HTTPException(
            status_code=409,
            detail="Friends have already chipped in for this wish, so it can't be reserved"
        )

    now = datetime.now(timezone.utc)
    held_here = db.query(Item).filter(
        Item.workspace_id == workspace_id,
        Item.reserved_by_id == user.id,
        Item.reserved_until > now
    ).count()
    if held_here >= settings.RESERVATION_MAX_PER_WISHLIST:
        raise HTTPException(
            status_code=409,
            detail=(
                f"You can reserve at most {settings.RESERVATION_MAX_PER_WISHLIST} "
                "wishes on one wishlist"
            )
        )

    item.reserved_by_id = user.id
    item.reserved_at = now
    item.reserved_until = now + timedelta(days=settings.RESERVATION_DAYS)
    db.commit()
    db.refresh(item)
    return item


def release(workspace_id: int, item_id: int, user: User, db: Session) -> Item:
    """The gifter who reserved it, or the wishlist owner, can release a reservation."""
    workspace, _ = workspace_service.check_workspace_permission(
        workspace_id, user, db, allowed_roles=READ_ROLES, allow_public_view=True
    )
    item = _locked_item(workspace_id, item_id, db)

    if not item_service.reservation_active(item):
        db.rollback()
        return item
    if item.reserved_by_id != user.id and workspace.owner_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the person who reserved this wish can release it"
        )

    item.reserved_by_id = None
    item.reserved_at = None
    item.reserved_until = None
    db.commit()
    db.refresh(item)
    return item
