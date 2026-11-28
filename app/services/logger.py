"""Async request-log writer.  Inserts are fire-and-forget so they
never slow down the gateway response."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RequestLog


async def log_request(
    db: AsyncSession,
    *,
    api_key_id: UUID,
    method: str,
    path: str,
    status_code: int,
    rate_limited: bool,
) -> None:
    entry = RequestLog(
        api_key_id=api_key_id,
        method=method,
        path=path,
        status_code=status_code,
        rate_limited=rate_limited,
    )
    db.add(entry)
    await db.commit()
