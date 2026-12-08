from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="JUSTIF_", extra="ignore")

    database_url: str = "postgresql+psycopg://justif:justif@localhost:5432/justif"

    s3_endpoint: str = "http://localhost:8333"
    s3_access_key: str = "justif"
    s3_secret_key: str = "justif-dev-secret"  # noqa: S105 (local dev default only)
    s3_bucket: str = "justif-documents"

    public_url: str = "http://localhost:8080"
    cookie_secure: bool = False
    session_days: int = 30

    @property
    def libpq_url(self) -> str:
        """Same database as a plain libpq URL (used by the Procrastinate worker)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
