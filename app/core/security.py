from datetime import datetime, timedelta, timezone

from jose import jwt

from app.core.config import settings


# Generate your application's JWT
def create_access_token(user_data: dict):
    payload = {
        "sub": user_data["email"],
        "name": user_data["name"],
        "exp": datetime.now(timezone.utc) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )
    }

    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM
    )


# Raises jose.JWTError if the token is invalid or expired
def decode_access_token(token: str) -> dict:
    return jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM]
    )
