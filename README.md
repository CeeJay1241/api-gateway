# Rate-Limited API Gateway

A backend service that sits in front of other APIs, manages developer API keys, enforces per-key sliding-window rate limits, proxies requests to upstream services, and logs every request for analytics.

Built with **FastAPI**, **PostgreSQL**, **Redis**, and deployable to **Railway**.

---

## Architecture

```
Client  ──▶  FastAPI Gateway  ──▶  Upstream API
                │      │
                │      ├── Redis (rate-limit counters)
                │      └── PostgreSQL (accounts, keys, logs)
                │
                └── Returns response + X-RateLimit-* headers
```

### Request lifecycle

1. Client sends a request to `/gw/{path}` with an `X-API-Key` header.
2. The gateway looks up the key in PostgreSQL and confirms it's active.
3. The sliding-window rate limiter checks the key's request count in Redis.
4. **If under the limit** → the request is forwarded to the upstream service via `httpx`, and the response is returned to the client with rate-limit headers.
5. **If over the limit** → a `429 Too Many Requests` response is returned with a `Retry-After` header.
6. Every request (allowed or denied) is logged to the `request_logs` table.

---

## Rate-Limiting Algorithm: Sliding Window (Redis Sorted Sets)

### Why not a fixed counter?

A fixed counter that resets every 60 seconds has a boundary problem: a client can fire 100 requests at second 59, then 100 more at second 61 — 200 requests in 2 seconds despite a "100 per minute" limit. The window reset creates a spike.

### How the sliding window works

Each API key gets a Redis **sorted set** at key `ratelimit:{api_key}`.

- **Members**: unique request IDs (UUIDs)
- **Scores**: Unix timestamps of when each request arrived

On every incoming request:

| Step | Redis command | Purpose |
|------|--------------|---------|
| 1 | `ZREMRANGEBYSCORE key -inf (now - 60)` | Evict all entries older than the window |
| 2 | `ZCARD key` | Count how many requests remain in the window |
| 3 | `ZADD key {uuid: now}` | If count < limit, add this request |
| 4 | `EXPIRE key 60` | Auto-cleanup if the key goes idle |

Steps 1–2 run in an atomic pipeline. If the count from step 2 is already at the limit, the request is denied and steps 3–4 are skipped.

### Why this is better

The window slides continuously with real time — there's no fixed boundary to game. At any given moment, the count reflects exactly how many requests arrived in the last N seconds.

### Time complexity

- `ZREMRANGEBYSCORE`: O(log N + M) where M = removed elements
- `ZCARD`: O(1)
- `ZADD`: O(log N)

For a 100-request window, this is effectively O(1) per request.

---

## Database Schema

### `accounts`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID | Primary key |
| `email` | VARCHAR(320) | Unique |
| `hashed_password` | TEXT | bcrypt hash |
| `is_active` | BOOLEAN | Soft-delete flag |
| `created_at` | TIMESTAMPTZ | Auto-set |

### `api_keys`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID | Primary key |
| `key` | VARCHAR(64) | Unique, indexed — the `gw_` prefixed token |
| `label` | VARCHAR(100) | Optional human-readable name |
| `tier` | ENUM(free, paid) | Determines rate-limit ceiling |
| `is_active` | BOOLEAN | Revoked keys are deactivated |
| `created_at` | TIMESTAMPTZ | Auto-set |
| `account_id` | UUID | FK → accounts.id (CASCADE) |

### `request_logs`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID | Primary key |
| `api_key_id` | UUID | FK → api_keys.id (CASCADE) |
| `timestamp` | TIMESTAMPTZ | When the request arrived |
| `method` | VARCHAR(10) | GET, POST, etc. |
| `path` | TEXT | The gateway path hit |
| `status_code` | INTEGER | Upstream status or 429 |
| `rate_limited` | BOOLEAN | True if the request was denied |

**Composite index**: `(api_key_id, timestamp)` on `request_logs` — optimizes the analytics queries that filter by key and time range.

### Relationships

```
Account  1 ──▶ N  ApiKey  1 ──▶ N  RequestLog
```

Each account can have multiple keys (e.g., one free key for development, one paid key for production). Each key accumulates its own request logs.

---

## API Endpoints

### Auth
| Method | Path | Description |
|--------|------|-------------|
| POST | `/auth/register` | Create account, returns JWT |
| POST | `/auth/login` | Authenticate, returns JWT |

### Key Management (requires JWT)
| Method | Path | Description |
|--------|------|-------------|
| POST | `/keys/` | Generate a new API key |
| GET | `/keys/` | List your keys |
| DELETE | `/keys/{key_id}` | Revoke a key |

### Gateway (requires X-API-Key header)
| Method | Path | Description |
|--------|------|-------------|
| ANY | `/gw/{path}` | Proxy to upstream with rate limiting |

### Analytics (requires JWT)
| Method | Path | Description |
|--------|------|-------------|
| GET | `/analytics/{key_id}` | Usage stats for a key |

### Response Headers on Gateway Requests
| Header | Meaning |
|--------|---------|
| `X-RateLimit-Limit` | Max requests allowed in the window |
| `X-RateLimit-Remaining` | Requests left in the current window |
| `X-RateLimit-Reset` | Unix timestamp when the window resets |
| `Retry-After` | Seconds to wait (only on 429 responses) |

---

## Rate-Limit Tiers

| Tier | Requests per window | Window size |
|------|-------------------|-------------|
| `free` | 100 | 60 seconds |
| `paid` | 1,000 | 60 seconds |

Configurable via environment variables: `FREE_TIER_LIMIT`, `PAID_TIER_LIMIT`, `RATE_LIMIT_WINDOW`.

---

## Local Development

```bash
# Start PostgreSQL and Redis
docker compose up -d postgres redis

# Install dependencies
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Copy and edit environment config
cp .env.example .env

# Run the server (auto-creates tables on startup)
uvicorn app.main:app --reload

# Open docs
open http://localhost:8000/docs
```

## Deploy to Railway

1. Push this repo to GitHub.
2. Create a new project on [Railway](https://railway.app).
3. Add a **PostgreSQL** plugin and a **Redis** plugin.
4. Add your GitHub repo as a service.
5. Set the environment variables (`DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`).
   - Railway auto-injects `DATABASE_URL` and `REDIS_URL` from the plugins — just rename them to match the asyncpg format (`postgresql+asyncpg://...`).
6. Deploy. The `railway.toml` and `Dockerfile` handle the rest.

---

## Project Structure

```
api-gateway/
├── app/
│   ├── core/
│   │   ├── config.py          # Pydantic settings from env vars
│   │   ├── database.py        # Async SQLAlchemy engine + session
│   │   ├── redis.py           # Redis connection pool
│   │   └── security.py        # Password hashing, JWT, key generation
│   ├── middleware/
│   ├── routers/
│   │   ├── _deps.py           # Shared auth dependency
│   │   ├── analytics.py       # GET /analytics/{key_id}
│   │   ├── auth.py            # POST /auth/register, /auth/login
│   │   ├── gateway.py         # ANY /gw/{path} — the proxy
│   │   └── keys.py            # CRUD for API keys
│   ├── services/
│   │   ├── logger.py          # Async request log writer
│   │   └── rate_limiter.py    # Sliding-window algorithm
│   ├── models.py              # SQLAlchemy ORM models
│   ├── schemas.py             # Pydantic request/response schemas
│   └── main.py                # FastAPI app + lifespan
├── alembic/                   # Database migrations
├── docker-compose.yml         # Local dev stack
├── Dockerfile
├── railway.toml               # Railway deployment config
├── Procfile
├── requirements.txt
└── README.md
```
