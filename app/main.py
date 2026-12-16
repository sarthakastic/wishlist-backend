from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app import models  # noqa: F401  (registers all tables on Base.metadata)
from app.api.deps import close_payment_gateway, close_payout_provider
from app.api.routes import (
    admin_payouts,
    auth,
    beneficiaries,
    contributions,
    items,
    payouts,
    receiving_accounts,
    users,
    webhooks,
    workspaces,
)
from app.core.config import settings
from app.db.base import Base
from app.db.session import engine

# TODO: replace with Alembic migrations
Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    # Close the payment providers' pooled HTTP connections
    close_payout_provider()
    close_payment_gateway()


app = FastAPI(lifespan=lifespan)

# Session middleware is required by Authlib
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SECRET_KEY
)

# Lets the browser frontend call the API with the auth cookie
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)


@app.get("/")
def home():
    return {"message": "FastAPI Google Login is running"}


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(workspaces.router)
app.include_router(items.router)
app.include_router(beneficiaries.router)
app.include_router(payouts.router)
app.include_router(admin_payouts.router)
app.include_router(receiving_accounts.router)
app.include_router(contributions.router)
app.include_router(webhooks.router)
