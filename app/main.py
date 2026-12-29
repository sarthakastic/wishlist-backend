from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app import models  # noqa: F401  (registers all tables on Base.metadata)
from app.api.deps import close_payment_gateway
from app.api.routes import (
    auth,
    contributions,
    invitations,
    items,
    link_preview,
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
    # Close the payment gateway's pooled HTTP connections
    close_payment_gateway()


app = FastAPI(lifespan=lifespan)

# Session middleware is required by Authlib
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SECRET_KEY,
    https_only=settings.COOKIE_SECURE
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
app.include_router(invitations.router)
app.include_router(items.router)
app.include_router(link_preview.router)
app.include_router(receiving_accounts.router)
app.include_router(contributions.router)
app.include_router(webhooks.router)
