from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Item
from app.schemas import ItemCreate, ItemUpdate


def reservation_active(item: Item) -> bool:
    return bool(
        item.reserved_by_id
        and item.reserved_until
        and item.reserved_until > datetime.now(timezone.utc)
    )


def serialize_reservation(item: Item, viewer_id: int | None) -> dict | None:
    """Whether the wish is reserved, never by whom (keeps the gift a surprise)."""
    if not reservation_active(item):
        return None
    return {
        "by_you": viewer_id is not None and item.reserved_by_id == viewer_id,
        "until": item.reserved_until
    }


def serialize_item(item: Item, viewer_id: int | None = None) -> dict:
    return {
        "id": item.id,
        "workspace_id": item.workspace_id,
        "name": item.name,
        "amount": item.amount,
        "url": item.url,
        "status": item.status,
        "reservation": serialize_reservation(item, viewer_id)
    }


def list_items(
    workspace_id: int,
    db: Session,
    status: str | None = None
) -> list[Item]:
    query = db.query(Item).filter(Item.workspace_id == workspace_id)

    if status:
        query = query.filter(Item.status == status)

    return query.order_by(Item.id).all()


def get_item(workspace_id: int, item_id: int, db: Session) -> Item:
    item = db.query(Item).filter(
        Item.id == item_id,
        Item.workspace_id == workspace_id
    ).first()

    if not item:
        raise HTTPException(
            status_code=404,
            detail="Item not found"
        )

    return item


def create_item(workspace_id: int, item_data: ItemCreate, db: Session) -> Item:
    item = Item(
        workspace_id=workspace_id,
        name=item_data.name,
        amount=item_data.amount,
        url=str(item_data.url) if item_data.url else None,
        status=item_data.status
    )

    db.add(item)
    db.commit()
    db.refresh(item)

    return item


def update_item(item: Item, item_data: ItemUpdate, db: Session) -> Item:
    update_data = item_data.model_dump(exclude_unset=True)

    if "url" in update_data and update_data["url"] is not None:
        update_data["url"] = str(update_data["url"])

    for key, value in update_data.items():
        setattr(item, key, value)

    db.commit()
    db.refresh(item)

    return item


def delete_item(item: Item, db: Session):
    db.delete(item)
    db.commit()
