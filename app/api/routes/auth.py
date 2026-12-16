from authlib.integrations.base_client import OAuthError
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.integrations.google_oauth import oauth
from app.services.auth_service import get_or_create_google_user

router = APIRouter(tags=["auth"])


def login_error_redirect(reason: str) -> RedirectResponse:
    return RedirectResponse(
        f"{settings.FRONTEND_URL}/login?error={reason}",
        status_code=302
    )


# Step 1: Redirect user to Google login
@router.get("/auth/google/login")
async def google_login(request: Request):
    return await oauth.google.authorize_redirect(
        request,
        settings.GOOGLE_REDIRECT_URI
    )


# Step 2: Google redirects back here; we set the auth cookie and send the
# browser on to the frontend
@router.get("/app/auth/google/callback")
async def google_callback(request: Request, db: Session = Depends(get_db)):

    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        # e.g. the user cancelled on Google's consent screen
        return login_error_redirect("google_denied")

    # Extract user information from Google's ID token
    user_info = token.get("userinfo")

    if not user_info:
        return login_error_redirect("google_userinfo")

    user_data = {
        "google_id": user_info["sub"],
        "name": user_info.get("name"),
        "email": user_info["email"],
        "picture": user_info.get("picture")
    }

    user = get_or_create_google_user(user_data, db)

    # Generate your own JWT; "sub" must match the stored email used for lookups
    access_token = create_access_token({
        "email": user.email,
        "name": user_data["name"]
    })

    response = RedirectResponse(
        f"{settings.FRONTEND_URL}/dashboard",
        status_code=302
    )

    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=access_token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        path="/"
    )

    return response


@router.post("/auth/logout")
def logout():
    response = JSONResponse({"message": "Logged out successfully"})

    response.delete_cookie(
        key=settings.AUTH_COOKIE_NAME,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        path="/"
    )

    return response
