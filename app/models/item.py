from sqlalchemy import Column, Integer, String, Text, Numeric, ForeignKey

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
