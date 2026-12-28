from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, HttpUrl


class LinkPreviewRequest(BaseModel):
    url: HttpUrl


class LinkPreviewResponse(BaseModel):
    # Null when the shop's page doesn't say, or can't be read
    name: str | None
    amount: Decimal | None
    shop: str
    # "page": read from the shop. "link": the name was worked out from the address
    source: Literal["page", "link"] | None
