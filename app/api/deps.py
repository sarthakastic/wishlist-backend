import logging
import threading

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rate_limit import (
    beneficiary_write_limiter,
    contribution_create_limiter,
    receiving_account_write_limiter,
)
from app.core.security import decode_access_token
from app.db.session import get_db
from app.integrations.cashfree import build_cashfree_gateway, build_cashfree_provider
from app.integrations.payment_gateway import PaymentGateway
from app.integrations.payout_provider import PayoutProvider, ProviderNotConfigured
from app.models import User
from app.services.auth_service import get_user_by_email

logger = logging.getLogger(__name__)

# auto_error=False so browser clients can authenticate with the cookie instead
security = HTTPBearer(auto_error=False)


# Returns the decoded JWT payload, from the Bearer header or the auth cookie
def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security)
):
    if credentials:
        token = credentials.credentials
    else:
        token = request.cookies.get(settings.AUTH_COOKIE_NAME)

    if not token:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"}
        )

    try:
        return decode_access_token(token)

    except JWTError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )


# Returns the User row for the authenticated token
def get_current_db_user(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user)
) -> User:
    user = get_user_by_email(current_user["sub"], db)

    if not user:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    return user


# Only allowlisted users (PAYOUT_ADMIN_EMAILS) may allocate money or trigger payouts
def require_payout_admin(user: User = Depends(get_current_db_user)) -> User:
    if user.email.lower() not in settings.PAYOUT_ADMIN_EMAILS:
        raise HTTPException(
            status_code=403,
            detail="You don't have permission to manage payouts"
        )

    return user


def limit_beneficiary_writes(user: User = Depends(get_current_db_user)) -> User:
    beneficiary_write_limiter.check(f"beneficiary:{user.id}")
    return user


def limit_receiving_account_writes(user: User = Depends(get_current_db_user)) -> User:
    receiving_account_write_limiter.check(f"receiving:{user.id}")
    return user


def limit_contribution_creates(user: User = Depends(get_current_db_user)) -> User:
    contribution_create_limiter.check(f"contribution:{user.id}")
    return user


_payout_provider: PayoutProvider | None = None
_payout_provider_lock = threading.Lock()


# One shared provider (and HTTP connection pool) per process
def get_payout_provider() -> PayoutProvider:
    global _payout_provider

    with _payout_provider_lock:
        if _payout_provider is None:
            try:
                _payout_provider = build_cashfree_provider()
            except ProviderNotConfigured:
                logger.error("payout provider credentials are missing")
                raise HTTPException(
                    status_code=503,
                    detail="Payouts are not configured"
                )

    return _payout_provider


def close_payout_provider() -> None:
    global _payout_provider

    with _payout_provider_lock:
        if _payout_provider is not None:
            _payout_provider.close()
            _payout_provider = None


_payment_gateway: PaymentGateway | None = None
_payment_gateway_lock = threading.Lock()


# Contributions gateway (Cashfree PG + Easy Split): one shared client per process
def get_payment_gateway() -> PaymentGateway:
    global _payment_gateway

    with _payment_gateway_lock:
        if _payment_gateway is None:
            try:
                _payment_gateway = build_cashfree_gateway()
            except ProviderNotConfigured:
                logger.error("payment gateway credentials are missing")
                raise HTTPException(
                    status_code=503,
                    detail="Contributions are not configured"
                )

    return _payment_gateway


def close_payment_gateway() -> None:
    global _payment_gateway

    with _payment_gateway_lock:
        if _payment_gateway is not None:
            _payment_gateway.close()
            _payment_gateway = None
