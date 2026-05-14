"""Unit tests for app.config.Settings -- focus on env-var parsing edge cases."""

import pytest

from app.config import Settings, get_settings


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    get_settings.cache_clear()


def _set_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("REDIS_URL", "redis://h:6379/0")
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)


@pytest.mark.unit
def test_cors_allowed_origins_accepts_comma_separated_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:5173")

    settings = Settings()  # type: ignore[call-arg]

    assert settings.CORS_ALLOWED_ORIGINS == [
        "http://localhost:3000",
        "http://localhost:5173",
    ]


@pytest.mark.unit
def test_cors_allowed_origins_accepts_json_array_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv(
        "CORS_ALLOWED_ORIGINS", '["https://borsadata.io","https://www.borsadata.io"]'
    )

    settings = Settings()  # type: ignore[call-arg]

    assert settings.CORS_ALLOWED_ORIGINS == [
        "https://borsadata.io",
        "https://www.borsadata.io",
    ]


@pytest.mark.unit
def test_cors_allowed_origins_strips_whitespace_and_drops_empty_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "  http://a.test , , http://b.test  ")

    settings = Settings()  # type: ignore[call-arg]

    assert settings.CORS_ALLOWED_ORIGINS == ["http://a.test", "http://b.test"]


@pytest.mark.unit
def test_cors_allowed_origins_falls_back_to_default_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)

    settings = Settings()  # type: ignore[call-arg]

    assert settings.CORS_ALLOWED_ORIGINS == [
        "http://localhost:3000",
        "http://localhost:5173",
    ]
