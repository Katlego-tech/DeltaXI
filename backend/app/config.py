"""Settings, read from environment variables. Every one has a default that works locally."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # An empty variable counts as unset, which is how Compose passes one that is not defined.
    model_config = SettingsConfigDict(env_prefix="DELTAXI_", env_ignore_empty=True)

    entry_id: int | None = Field(default=None, ge=1)
    league_size_cap: int = Field(default=100, ge=1)
    cors_origin: str = "http://localhost:3000"
    database_url: str = "postgresql+psycopg://localhost:5432/deltaxi"
    redis_url: str = "redis://localhost:6379/0"
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
