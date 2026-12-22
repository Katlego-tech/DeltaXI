"""Settings come from defaults and environment variables alone."""

import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(f"DELTAXI_{name.upper()}", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_defaults() -> None:
    settings = Settings()
    assert settings.entry_id is None
    assert settings.league_size_cap == 100
    assert settings.cors_origin == "http://localhost:3000"
    assert settings.anthropic_api_key is None
    assert settings.scheduler_enabled


def test_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELTAXI_ENTRY_ID", "101")
    monkeypatch.setenv("DELTAXI_LEAGUE_SIZE_CAP", "50")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "configured-for-this-test")
    settings = Settings()
    assert (settings.entry_id, settings.league_size_cap) == (101, 50)
    assert settings.anthropic_api_key is not None
    assert "configured-for-this-test" not in repr(settings)


@pytest.mark.parametrize("name", ["DELTAXI_ENTRY_ID", "DELTAXI_LEAGUE_SIZE_CAP"])
def test_values_below_one_are_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "0")
    with pytest.raises(ValidationError):
        Settings()
