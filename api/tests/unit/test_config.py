"""Unit tests for app.config.Settings -- focus on env-var parsing edge cases."""

import pytest
from pydantic import ValidationError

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
        "CORS_ALLOWED_ORIGINS", '["https://fineventa.io","https://www.fineventa.io"]'
    )

    settings = Settings()  # type: ignore[call-arg]

    assert settings.CORS_ALLOWED_ORIGINS == [
        "https://fineventa.io",
        "https://www.fineventa.io",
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


@pytest.mark.unit
def test_ai_primary_model_defaults_to_haiku_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.delenv("AI_PRIMARY_MODEL", raising=False)

    settings = Settings()  # type: ignore[call-arg]

    assert settings.AI_PRIMARY_MODEL == "claude-haiku-4-5-20251001"


@pytest.mark.unit
def test_ai_primary_model_accepts_registered_sonnet_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("AI_PRIMARY_MODEL", "claude-sonnet-4-6")

    settings = Settings()  # type: ignore[call-arg]

    assert settings.AI_PRIMARY_MODEL == "claude-sonnet-4-6"


@pytest.mark.unit
def test_ai_primary_model_rejects_unregistered_model_at_boot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("AI_PRIMARY_MODEL", "claude-fictional-99")

    with pytest.raises(ValidationError, match="not registered in MODEL_PRICING_PER_MTOK"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.unit
def test_sec_user_agent_defaults_to_none_in_development(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SEC_EDGAR_ENABLED", "false")

    settings = Settings()  # type: ignore[call-arg]

    assert settings.SEC_USER_AGENT is None


@pytest.mark.unit
def test_production_settings_reject_sec_edgar_enabled_without_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- production env with SEC enabled but no User-Agent
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("REDIS_URL", "rediss://h:6379/0")  # TLS required in prod
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SEC_EDGAR_ENABLED", "true")
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "x" * 32)

    # Act / Assert -- ValidationError raised at Settings construction
    with pytest.raises(ValidationError, match="SEC_USER_AGENT is required"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.unit
def test_production_settings_accept_sec_edgar_enabled_with_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("REDIS_URL", "rediss://h:6379/0")
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SEC_EDGAR_ENABLED", "true")
    monkeypatch.setenv("SEC_USER_AGENT", "FinEventa contact@fineventaapi.com")
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "x" * 32)

    # Should not raise
    settings = Settings()  # type: ignore[call-arg]
    assert settings.SEC_USER_AGENT == "FinEventa contact@fineventaapi.com"


@pytest.mark.unit
def test_production_settings_reject_tcmb_evds_enabled_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- production env with TCMB enabled but no API key
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("REDIS_URL", "rediss://h:6379/0")  # TLS required in prod
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TCMB_EVDS_ENABLED", "true")
    monkeypatch.delenv("TCMB_EVDS_API_KEY", raising=False)
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "x" * 32)

    # Act / Assert -- ValidationError raised at Settings construction
    with pytest.raises(ValidationError, match="TCMB_EVDS_API_KEY is required"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.unit
def test_production_settings_accept_tcmb_evds_enabled_with_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("REDIS_URL", "rediss://h:6379/0")
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TCMB_EVDS_ENABLED", "true")
    monkeypatch.setenv("TCMB_EVDS_API_KEY", "some-key")
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "x" * 32)

    # Should not raise
    settings = Settings()  # type: ignore[call-arg]
    assert settings.TCMB_EVDS_API_KEY == "some-key"


@pytest.mark.unit
def test_production_settings_accept_tcmb_evds_disabled_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("REDIS_URL", "rediss://h:6379/0")
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TCMB_EVDS_ENABLED", "false")
    monkeypatch.delenv("TCMB_EVDS_API_KEY", raising=False)
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "x" * 32)

    # Should not raise -- disabled adapter does not require the key
    settings = Settings()  # type: ignore[call-arg]
    assert settings.TCMB_EVDS_API_KEY is None
