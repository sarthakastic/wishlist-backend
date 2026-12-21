from sqlalchemy import Column, DateTime, ForeignKey, Integer, Numeric, String, Text

from app.core.constants import ItemStatus
from app.db.base import Base


class Item(Base):
    __tablename__ = "items"

    id = Column(Integer, primary_key=True, index=True)

    workspace_id = Column(
        Integer,
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    name = Column(String(255), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    url = Column(Text)

    status = Column(
        String(20),
        default=ItemStatus.PENDING,
        server_default=ItemStatus.PENDING,
        nullable=False
    )

    # A gifter's promise to give this wish in person: while active, no one can pay
    # towards it. Expires at reserved_until; who reserved it is never shown to others.
    reserved_by_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True
    )
    reserved_at = Column(DateTime(timezone=True))
    reserved_until = Column(DateTime(timezone=True))
