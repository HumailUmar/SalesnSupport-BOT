"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from app.api import api_router
from app.api.uploads import router as uploads_router
from app.bot.handler import init_bot_engine
from app.core.config import settings
from app.core.security import get_password_hash
from app.exceptions import AppError
from app.middleware.maintenance import register_maintenance_middleware
from app.middleware.ratelimit import RateLimitMiddleware
from app.mongo.client import close_mongo, init_mongo
from app.mongo.documents.user import User
from app.websocket.route import router as websocket_router


def _enforce_production_safety() -> None:
    if settings.environment != "production":
        return
    insecure: list[str] = []
    if settings.jwt_secret == "change-this-to-a-random-secret-key":
        insecure.append("JWT_SECRET")
    if settings.admin_password == "admin123":
        insecure.append("ADMIN_PASSWORD")
    if insecure:
        raise RuntimeError(
            "Refusing to start in production with insecure defaults still set: "
            + ", ".join(insecure)
        )


async def _bootstrap_admin_user() -> None:
    existing = await User.find_one(User.username == settings.admin_username)
    if existing is not None:
        return
    await User(
        username=settings.admin_username,
        password_hash=get_password_hash(settings.admin_password),
        role="admin",
    ).insert()
    logger.info(f"Bootstrap admin user created: {settings.admin_username}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    _enforce_production_safety()
    await init_mongo()
    await _bootstrap_admin_user()
    init_bot_engine()
    logger.info("Application startup complete")
    yield
    await close_mongo()
    logger.info("Application shutdown complete")


app = FastAPI(
    title="mchat - Multi-tenant AI Chat Platform",
    lifespan=lifespan,
)

if settings.force_https:
    app.add_middleware(HTTPSRedirectMiddleware)

cors_origins = (
    ["*"]
    if settings.cors_origins.strip() == "*"
    else [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if settings.rate_limit_enabled:
    app.add_middleware(
        RateLimitMiddleware,
        rate=settings.rate_limit_requests,
        per_seconds=settings.rate_limit_period,
        path_limits={
            "/api/auth/login": (settings.login_rate_limit, settings.login_rate_limit_period),
            "/api/widget": (settings.widget_rate_limit, settings.widget_rate_limit_period),
        },
    )

register_maintenance_middleware(app)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error_code": exc.error_code, "message": exc.message},
    )


app.include_router(api_router)
app.include_router(uploads_router)
app.include_router(websocket_router)
