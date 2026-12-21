from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_db_user
from app.core.constants import WorkspaceRole
from app.db.session import get_db
from app.models import User
from app.schemas import ItemCreate, ItemUpdate, ItemStatusValue
from app.services import item_service, reservation_service, workspace_service

router = APIRouter(prefix="/workspaces/{workspace_id}/items", tags=["items"])

READ_ROLES = [WorkspaceRole.OWNER, WorkspaceRole.EDITOR, WorkspaceRole.VIEWER]
WRITE_ROLES = [WorkspaceRole.OWNER, WorkspaceRole.EDITOR]


@router.post("")
def create_item(
    workspace_id: int,
    item_data: ItemCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=WRITE_ROLES
    )

    item = item_service.create_item(workspace_id, item_data, db)

    return {
        "message": "Item created successfully",
        "item": item_service.serialize_item(item, user.id)
    }


@router.get("")
def get_items(
    workspace_id: int,
    status: ItemStatusValue | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=READ_ROLES,
        allow_public_view=True
    )

    items = item_service.list_items(workspace_id, db, status)

    return {
        "count": len(items),
        "items": [item_service.serialize_item(item, user.id) for item in items]
    }


@router.get("/{item_id}")
def get_item(
    workspace_id: int,
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=READ_ROLES,
        allow_public_view=True
    )

    item = item_service.get_item(workspace_id, item_id, db)

    return item_service.serialize_item(item, user.id)


@router.put("/{item_id}")
def update_item(
    workspace_id: int,
    item_id: int,
    item_data: ItemUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=WRITE_ROLES
    )

    item = item_service.get_item(workspace_id, item_id, db)
    item = item_service.update_item(item, item_data, db)

    return {
        "message": "Item updated successfully",
        "item": item_service.serialize_item(item, user.id)
    }


@router.delete("/{item_id}")
def delete_item(
    workspace_id: int,
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    workspace_service.check_workspace_permission(
        workspace_id,
        user,
        db,
        allowed_roles=WRITE_ROLES
    )

    item = item_service.get_item(workspace_id, item_id, db)
    item_service.delete_item(item, db)

    return {
        "message": "Item deleted successfully",
        "item_id": item_id
    }


# Reserving: a gifter will give this wish in person, so no one else pays towards it
@router.post("/{item_id}/reservation")
def reserve_item(
    workspace_id: int,
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    item = reservation_service.reserve(workspace_id, item_id, user, db)

    return {
        "message": "Wish reserved",
        "item": item_service.serialize_item(item, user.id)
    }


@router.delete("/{item_id}/reservation")
def release_item(
    workspace_id: int,
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_db_user)
):
    item = reservation_service.release(workspace_id, item_id, user, db)

    return {
        "message": "Reservation released",
        "item": item_service.serialize_item(item, user.id)
    }
