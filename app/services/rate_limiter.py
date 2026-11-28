"""
Sliding-window rate limiter backed by Redis sorted sets.

Algorithm
---------
Each API key gets a Redis sorted set at key  `ratelimit:{api_key}`.

Every element in the set is a unique request ID (a UUID) whose *score*
is the Unix-epoch timestamp (float) of the request.

On each incoming request the limiter does the following **atomically
inside a Redis pipeline**:

1. ZREMRANGEBYSCORE  — evict every element whose score is older than
   `now - window_seconds`.  This trims the set to only the requests
   that fall inside the current sliding window.

2. ZCARD             — count how many requests remain.  If the count
   is already ≥ the tier's limit, the request is **denied**.

3. ZADD              — if allowed, add the new request with score = now.

4. EXPIRE            — reset the key's TTL to `window_seconds` so Redis
   auto-cleans idle keys.

Why sorted sets instead of a simple counter?
  A fixed counter resets abruptly at window boundaries ("I used 0
  requests, then 100 all at once right before the reset, then 100
  more right after").  The sorted-window approach tracks *exact*
  request timestamps, so the count always reflects the true number
  of requests in the trailing N seconds.  No boundary spikes.

Returned dataclass
------------------
`RateLimitResult` carries everything the middleware needs to build
the `X-RateLimit-*` response headers and decide whether to forward
or reject the request.
"""

import time
import uuid
from dataclasses import dataclass

import redis.asyncio as redis

from app.core.config import settings
from app.models import TierEnum


def _limit_for_tier(tier: TierEnum) -> int:
    """Return the max requests per window for a given tier."""
    if tier == TierEnum.paid:
        return settings.PAID_TIER_LIMIT
    return settings.FREE_TIER_LIMIT


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int              # max requests in the window
    remaining: int          # how many the caller can still make
    reset_at: float         # epoch timestamp when the window slides open
    retry_after: int | None # seconds to wait (only set when denied)


async def check_rate_limit(
    redis_conn: redis.Redis,
    api_key: str,
    tier: TierEnum,
) -> RateLimitResult:
    """
    Check (and record) one request against the sliding window.

    Returns a RateLimitResult indicating whether the request is allowed
    and what to put in the rate-limit response headers.
    """
    limit = _limit_for_tier(tier)
    window = settings.RATE_LIMIT_WINDOW
    now = time.time()
    window_start = now - window
    redis_key = f"ratelimit:{api_key}"
    request_id = str(uuid.uuid4())

    # --- atomic pipeline --------------------------------------------------
    pipe = redis_conn.pipeline(transaction=True)

    # 1. Remove entries outside the window
    pipe.zremrangebyscore(redis_key, "-inf", window_start)

    # 2. Count entries still inside the window
    pipe.zcard(redis_key)

    results = await pipe.execute()          # [removed_count, current_count]
    current_count: int = results[1]

    if current_count >= limit:
        # Denied — find the oldest entry to know when space opens up
        oldest = await redis_conn.zrange(redis_key, 0, 0, withscores=True)
        if oldest:
            oldest_ts = oldest[0][1]
            retry_after = int(oldest_ts + window - now) + 1
        else:
            retry_after = window
        return RateLimitResult(
            allowed=False,
            limit=limit,
            remaining=0,
            reset_at=now + retry_after,
            retry_after=retry_after,
        )

    # 3–4. Allowed — add this request and refresh the TTL
    pipe2 = redis_conn.pipeline(transaction=True)
    pipe2.zadd(redis_key, {request_id: now})
    pipe2.expire(redis_key, window)
    await pipe2.execute()

    remaining = limit - current_count - 1   # -1 for the request we just added

    return RateLimitResult(
        allowed=True,
        limit=limit,
        remaining=max(remaining, 0),
        reset_at=now + window,
        retry_after=None,
    )


async def get_current_usage(
    redis_conn: redis.Redis,
    api_key: str,
    tier: TierEnum,
) -> int:
    """Return how many requests are in the current sliding window."""
    window = settings.RATE_LIMIT_WINDOW
    now = time.time()
    redis_key = f"ratelimit:{api_key}"

    await redis_conn.zremrangebyscore(redis_key, "-inf", now - window)
    return await redis_conn.zcard(redis_key)
