from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# Line-art icons a wishlist can show (drawn by the frontend)
WishlistIcon = Literal["gift", "rings", "cake", "glasses", "house", "balloons", "cap", "tree"]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    visibility: Literal["public", "private"] = "private"
    icon: WishlistIcon | None = None
    contributor_emails: list[EmailStr] = Field(default_factory=list, max_length=20)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    visibility: Literal["public", "private"] | None = None
    # null goes back to the default icon
    icon: WishlistIcon | None = None


class ContributorAdd(BaseModel):
    email: EmailStr
    role: Literal["editor", "viewer"] = "editor"


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    visibility: str
    owner_id: int
