"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # App
    APP_NAME: str = "API Gateway"
    DEBUG: bool = False
    SECRET_KEY: str = "change-me-in-production"

    # PostgreSQL
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/api_gateway"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Rate limit defaults
    FREE_TIER_LIMIT: int = 100       # requests per window
    PAID_TIER_LIMIT: int = 1000      # requests per window
    RATE_LIMIT_WINDOW: int = 60      # window size in seconds

    # JWT
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Proxy target (the backend service the gateway forwards to)
    TARGET_BASE_URL: str = "https://httpbin.org"

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
