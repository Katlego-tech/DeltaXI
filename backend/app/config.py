"""Settings, read from environment variables. Every one has a default that works locally."""

from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ModelPrice(BaseModel):
    """US dollars per million tokens."""

    input: Decimal = Field(ge=0)
    output: Decimal = Field(ge=0)
    cache_read: Decimal = Field(ge=0)
    cache_write: Decimal = Field(ge=0)


def _price(input: str, output: str, cache_read: str, cache_write: str) -> ModelPrice:
    return ModelPrice(
        input=Decimal(input),
        output=Decimal(output),
        cache_read=Decimal(cache_read),
        cache_write=Decimal(cache_write),
    )


class Settings(BaseSettings):
    # An empty variable counts as unset, which is how Compose passes one that is not defined.
    model_config = SettingsConfigDict(env_prefix="DELTAXI_", env_ignore_empty=True)

    entry_id: int | None = Field(default=None, ge=1)
    league_size_cap: int = Field(default=100, ge=1)
    # Refresh the data by itself, for `entry_id`, while the app runs.
    scheduler_enabled: bool = True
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

    # The written summaries.
    narrative_model: str = "claude-opus-5-5"
    narrative_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    narrative_max_tokens: int = Field(default=16_000, ge=1)  # thinking counts too
    narrative_timeout_s: float = Field(default=120, gt=0)  # for one request
    narrative_max_retries: int = Field(default=2, ge=0)  # by the SDK, of what can be retried
    # Let the API answer with another model when this one declines.
    narrative_fallbacks: bool = True
    narrative_max_concurrent: int = Field(default=2, ge=1)
    narrative_api_error_cooldown_s: int = Field(default=600, ge=0)
    narrative_budget_usd_per_gw: Decimal = Field(default=Decimal("5.00"), ge=0)
    # Anthropic's price list, checked 2026-12-22. A fallback may be answered by the other two.
    narrative_prices: dict[str, ModelPrice] = {
        "claude-opus-5-5": _price("4.00", "20.00", "0.20", "5.00"),
        "claude-opus-5": _price("5.00", "25.00", "0.50", "6.25"),
        "claude-opus-4-8": _price("5.00", "25.00", "0.50", "6.25"),
    }

    @model_validator(mode="after")
    def _model_has_a_price(self) -> Self:
        if self.narrative_model not in self.narrative_prices:
            raise ValueError(
                f"narrative_prices has no entry for narrative_model {self.narrative_model!r}, "
                "so the spend ceiling could not be kept"
            )
        return self
