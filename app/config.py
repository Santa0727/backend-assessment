from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://assessment:assessment@localhost:5433/events_db"
    redis_url: str = "redis://localhost:6380"

    provider_a_api_key: str = "test-key-a"
    provider_b_api_key: str = "test-key-b"

    log_level: str = "INFO"
    env: str = "development"

    cache_ttl_seconds: int = 300
    sync_cooldown_seconds: int = 3600

    provider_b_page_size: int = 20
    provider_b_max_pages: int = 50

    model_config = {"env_file": ".env"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
