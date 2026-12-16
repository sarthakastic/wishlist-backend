from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token


def test_sign_in_lasts_seven_days_by_default():
    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 7 * 24 * 60

    token = create_access_token({"email": "asha@example.com", "name": "Asha"})
    expires = datetime.fromtimestamp(decode_access_token(token)["exp"], timezone.utc)

    left = expires - datetime.now(timezone.utc)
    assert timedelta(days=7) - timedelta(minutes=1) < left <= timedelta(days=7)
