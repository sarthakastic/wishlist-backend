# Import every model here so Base.metadata knows about all tables
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceInvitation, WorkspaceMember
from app.models.item import Item
from app.models.webhook_event import WebhookEvent
from app.models.contribution import ReceivingAccount, Contribution

__all__ = [
    "User",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceInvitation",
    "Item",
    "WebhookEvent",
    "ReceivingAccount",
    "Contribution",
]
