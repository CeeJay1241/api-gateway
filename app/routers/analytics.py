"""Usage analytics for API-key owners."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import settings
from app.core.redis import get_redis
from app.models import ApiKey, RequestLog, TierEnum
from app.schemas import AnalyticsResponse, HourlyBucket
from app.services.rate_limiter import get_current_usage, _limit_for_tier
from app.routers._deps import get_current_account_id

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/{key_id}", response_model=AnalyticsResponse)
async def get_key_analytics(
    key_id: UUID,
    account_id: UUID = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db),
):
    """Return usage stats for a single API key owned by the caller."""

    # Verify ownership
    result = await db.execute(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.account_id == account_id)
    )
    api_key = result.scalar_one_or_none()
    if not api_key:
        raise HTTPException(status_code=404, detail="Key not found")

    now = datetime.now(timezone.utc)
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    twenty_four_hours_ago = now - timedelta(hours=24)

    # Total requests today
    total_today = await db.scalar(
        select(func.count()).where(
            and_(
                RequestLog.api_key_id == key_id,
                RequestLog.timestamp >= start_of_today,
            )
        )
    ) or 0

    # Rate-limited count today
    limited_today = await db.scalar(
        select(func.count()).where(
            and_(
                RequestLog.api_key_id == key_id,
                RequestLog.timestamp >= start_of_today,
                RequestLog.rate_limited.is_(True),
            )
        )
    ) or 0

    # Hourly breakdown over the last 24 hours
    hourly_rows = (
        await db.execute(
            select(
                func.date_trunc("hour", RequestLog.timestamp).label("hour"),
                func.count().label("cnt"),
            )
            .where(
                and_(
                    RequestLog.api_key_id == key_id,
                    RequestLog.timestamp >= twenty_four_hours_ago,
                )
            )
            .group_by("hour")
            .order_by("hour")
        )
    ).all()

    hourly = [
        HourlyBucket(hour=row.hour.isoformat(), count=row.cnt)
        for row in hourly_rows
    ]

    # Current sliding-window remaining (from Redis)
    redis_conn = await get_redis()
    current_used = await get_current_usage(redis_conn, api_key.key, api_key.tier)
    limit = _limit_for_tier(api_key.tier)

    return AnalyticsResponse(
        api_key_id=key_id,
        total_requests_today=total_today,
        rate_limited_today=limited_today,
        hourly_breakdown=hourly,
        current_window_remaining=max(limit - current_used, 0),
        tier=api_key.tier,
        window_seconds=settings.RATE_LIMIT_WINDOW,
        max_requests_per_window=limit,
    )
