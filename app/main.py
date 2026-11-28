"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import settings
from app.core.database import engine
from app.core.redis import close_redis, get_redis
from app.models import Base
from app.routers import analytics, auth, gateway, keys


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: create tables + warm Redis.  Shutdown: close connections."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await get_redis()
    yield
    await close_redis()
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    description=(
        "A rate-limited API gateway that manages API keys, enforces "
        "per-key sliding-window rate limits via Redis, proxies requests "
        "to upstream services, and logs usage for analytics."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# --- Routers ---------------------------------------------------------------
app.include_router(auth.router)
app.include_router(keys.router)
app.include_router(analytics.router)
app.include_router(gateway.router)


@app.get("/health", tags=["health"])
async def health_check():
    return {"status": "healthy"}
