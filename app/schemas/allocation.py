from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class AllocationRecipient(BaseModel):
    user_id: int
    # Use either fixed amounts for every recipient, or weights for every recipient
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    weight: Decimal | None = Field(default=None, gt=0, max_digits=8, decimal_places=4)


class AllocationCreate(BaseModel):
    # The collected payment this allocation divides (e.g. a payment gateway order id)
    payment_reference: str = Field(
        min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$"
    )
    gross_amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    currency: Literal["INR"] = "INR"
    # Weight mode only; defaults to PLATFORM_COMMISSION_PERCENT.
    # In amount mode the commission is whatever is left after recipient amounts.
    commission_percent: Decimal | None = Field(
        default=None, ge=0, le=100, max_digits=5, decimal_places=2
    )
    recipients: list[AllocationRecipient] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def consistent_mode(self):
        with_amount = [r.amount is not None for r in self.recipients]
        with_weight = [r.weight is not None for r in self.recipients]

        if any(a and w for a, w in zip(with_amount, with_weight)):
            raise ValueError("A recipient cannot have both amount and weight")
        if not (all(with_amount) or all(with_weight)):
            raise ValueError("Give every recipient an amount, or every recipient a weight")
        if all(with_amount) and self.commission_percent is not None:
            raise ValueError(
                "commission_percent only applies to weights; with amounts the "
                "commission is the remainder"
            )

        user_ids = [r.user_id for r in self.recipients]
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("Each recipient can appear only once")
        return self
