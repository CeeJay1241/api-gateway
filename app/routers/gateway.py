"""
Gateway proxy — the core request path.

Any request to  /gw/{path}  is intercepted here:
  1. Extract the API key from the  X-API-Key  header.
  2. Look the key up in PostgreSQL and confirm it's active.
  3. Run the sliding-window rate limiter against Redis.
  4. If allowed, forward the request to the target backend via httpx.
  5. Log the request (allowed or denied) to PostgreSQL.
  6. Return the upstream response (or a 429) to the caller.
"""

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.redis import get_redis
from app.models import ApiKey
from app.services.logger import log_request
from app.services.rate_limiter import check_rate_limit

router = APIRouter(prefix="/gw", tags=["gateway"])

# Reusable async HTTP client for forwarding requests
_http_client: httpx.AsyncClient | None = None


async def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


def _rate_limit_headers(result) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(result.limit),
        "X-RateLimit-Remaining": str(result.remaining),
        "X-RateLimit-Reset": str(int(result.reset_at)),
    }


@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(
    path: str,
    request: Request,
    x_api_key: str = Header(..., alias="X-API-Key"),
    db: AsyncSession = Depends(get_db),
):
    """Forward a request through the gateway after key + rate-limit checks."""

    # --- 1. Validate API key -----------------------------------------------
    result = await db.execute(
        select(ApiKey).where(ApiKey.key == x_api_key, ApiKey.is_active.is_(True))
    )
    api_key = result.scalar_one_or_none()
    if not api_key:
        raise HTTPException(status_code=401, detail="Invalid or inactive API key")

    # --- 2. Rate-limit check -----------------------------------------------
    redis_conn = await get_redis()
    rl = await check_rate_limit(redis_conn, api_key.key, api_key.tier)

    if not rl.allowed:
        # Log the denied request
        await log_request(
            db,
            api_key_id=api_key.id,
            method=request.method,
            path=f"/gw/{path}",
            status_code=429,
            rate_limited=True,
        )
        return Response(
            content='{"detail":"Rate limit exceeded"}',
            status_code=429,
            media_type="application/json",
            headers={
                **_rate_limit_headers(rl),
                "Retry-After": str(rl.retry_after),
            },
        )

    # --- 3. Forward to upstream --------------------------------------------
    target_url = f"{settings.TARGET_BASE_URL}/{path}"
    body = await request.body()

    # Strip hop-by-hop headers; forward the rest
    forward_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "x-api-key", "connection", "transfer-encoding")
    }

    client = await _get_client()
    upstream_response = await client.request(
        method=request.method,
        url=target_url,
        headers=forward_headers,
        content=body,
        params=dict(request.query_params),
    )

    # --- 4. Log the allowed request ----------------------------------------
    await log_request(
        db,
        api_key_id=api_key.id,
        method=request.method,
        path=f"/gw/{path}",
        status_code=upstream_response.status_code,
        rate_limited=False,
    )

    # --- 5. Return upstream response with rate-limit headers ----------------
    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        media_type=upstream_response.headers.get("content-type", "application/json"),
        headers=_rate_limit_headers(rl),
    )
