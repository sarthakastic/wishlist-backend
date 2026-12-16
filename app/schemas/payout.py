from typing import Literal

from pydantic import BaseModel, Field

# Cashfree Payouts V2 transfer_mode values that apply to bank / UPI beneficiaries
TransferMode = Literal["banktransfer", "imps", "neft", "rtgs", "upi"]


class PayoutCreate(BaseModel):
    allocation_line_id: int
    transfer_mode: TransferMode | None = None
    remarks: str | None = Field(
        default=None, max_length=70, pattern=r"^[A-Za-z0-9 ]*$"
    )


class PayoutRetry(BaseModel):
    transfer_mode: TransferMode | None = None
