from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator

ItemStatusValue = Literal["pending", "finished"]


class ItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    url: HttpUrl | None = None
    status: ItemStatusValue = "pending"


class ItemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    amount: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    # Sending url: null clears it
    url: HttpUrl | None = None
    status: ItemStatusValue | None = None

    # Omitting these keeps them; explicitly sending null is not allowed
    @field_validator("name", "amount", "status")
    @classmethod
    def not_null(cls, value):
        if value is None:
            raise ValueError("cannot be null")
        return value
