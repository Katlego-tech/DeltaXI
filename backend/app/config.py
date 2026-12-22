"""Settings, read from environment variables. Every one has a default that works locally."""

from decimal import Decimal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # An empty variable counts as unset, which is how Compose passes one that is not defined.
    model_config = SettingsConfigDict(env_prefix="DELTAXI_", env_ignore_empty=True)

    entry_id: int | None = Field(default=None, ge=1)
    league_size_cap: int = Field(default=100, ge=1)
    # Percentages of managers, compared with FPL's `selected_by_percent` and with ML-Own.
    template_ownership_pct: Decimal = Field(default=Decimal("25.0"), ge=0, le=100)
    differential_ownership_pct: Decimal = Field(default=Decimal("5.0"), ge=0, le=100)
    # A run is tough when the next-3 average FDR (1 to 5) is at or above this.
    tough_run_fdr: Decimal = Field(default=Decimal("3.67"), ge=1, le=5)
    # The change between a team's previous-5 and next-5 average FDR that counts as a swing.
    fixture_swing_fdr: Decimal = Field(default=Decimal("1.0"), gt=0, le=4)
    # Points per remaining gameweek behind a league leader from which chasing means taking risk.
    minileague_chase_pts_per_gw: Decimal = Field(default=Decimal("2.0"), gt=0)
    cors_origin: str = "http://localhost:3000"
    database_url: str = "postgresql+psycopg://localhost:5432/deltaxi"
    redis_url: str = "redis://localhost:6379/0"
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
