from fastapi import APIRouter, Depends

from app.api.deps import limit_link_previews
from app.models import User
from app.schemas import LinkPreviewRequest, LinkPreviewResponse
from app.services import link_preview_service

router = APIRouter(tags=["link preview"])


# Suggests a wish's name and price from a product link. Saves nothing.
@router.post("/link-preview", response_model=LinkPreviewResponse)
def preview_link(
    data: LinkPreviewRequest,
    _user: User = Depends(limit_link_previews)
):
    return link_preview_service.preview(str(data.url))
