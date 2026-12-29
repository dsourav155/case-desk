from pathlib import Path

import pytest
from pydantic import ValidationError

from casedesk.config import Settings, load_settings

DB = "postgresql://api:db-password@localhost/casedesk"
MINIMAL = {"DATABASE_URL": DB}
PROD = {
    "DATABASE_URL": f"{DB}?sslmode=require",
    "CASE_ENV": "prod",
    "CASE_WEB_ORIGIN": "https://desk.example",
    "CASE_LLM_PROVIDER": "cloudflare",
    "CASE_LLM_BASE_URL": "https://llm.example/v1",
    "CASE_LLM_MODEL": "@cf/google/gemma-4-26b-a4b-it",
    "CASE_LLM_API_KEY": "llm-secret",
    "CASE_EMBED_PROVIDER": "cloudflare",
    "CASE_HUB_URL": "https://hub.example/mcp",
    "CASE_HUB_KEY": "hub-secret",
}


def test_defaults() -> None:
    settings = load_settings(MINIMAL)
    assert settings.database_url.get_secret_value() == DB
    assert settings.env == "dev"
    assert settings.llm_provider == "fake"
    assert settings.embed_provider == "fake"
    assert settings.jwks_url == "http://localhost:3000/api/auth/jwks"
    assert (settings.app_daily_neurons, settings.max_file_mb, settings.max_pages) == (9000, 20, 500)


def test_production_settings_accepted() -> None:
    settings = load_settings(PROD)
    assert settings.env == "prod"
    assert settings.jwks_url == "https://desk.example/api/auth/jwks"


@pytest.mark.parametrize("env", [{}, {"DATABASE_URL": ""}])
def test_missing_database_url_refused(env: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        load_settings(env)


@pytest.mark.parametrize("value", ["5", ""])
def test_unknown_case_variable_refused(value: str) -> None:
    with pytest.raises(ValidationError, match="CASE_MAX_PAGE\n"):
        load_settings({**MINIMAL, "CASE_MAX_PAGE": value})


def test_variables_of_other_programs_ignored() -> None:
    load_settings({**MINIMAL, "PATH": "/bin", "HOME": "/home/x"})


def test_example_file_lists_only_known_variables() -> None:
    lines = (Path(__file__).parents[3] / ".env.example").read_text().splitlines()
    example = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    load_settings({**example, "DATABASE_URL": DB})


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"CASE_LLM_PROVIDER": "fake"}, "CASE_LLM_PROVIDER"),
        ({"CASE_LLM_MODEL": "a-model-without-a-price"}, "CASE_LLM_MODEL"),
        ({"CASE_EMBED_PROVIDER": "fake"}, "CASE_EMBED_PROVIDER"),
        ({"CASE_EMBED_PROVIDER": "ollama"}, "CASE_EMBED_PROVIDER"),
        ({"DATABASE_URL": DB}, "sslmode"),
        ({"DATABASE_URL": f"{DB}?sslmode=disable"}, "sslmode"),
        ({"DATABASE_URL": f"{DB}?sslmode=require&sslmode=disable"}, "sslmode"),
        ({"CASE_WEB_ORIGIN": "http://desk.example"}, "CASE_WEB_ORIGIN"),
        ({"CASE_JWKS_URL": "http://desk.example/jwks"}, "CASE_JWKS_URL"),
        ({"CASE_HUB_URL": "http://hub.example/mcp"}, "CASE_HUB_URL"),
    ],
)
def test_unsafe_production_settings_refused(change: dict[str, str], named: str) -> None:
    with pytest.raises(ValidationError, match=named):
        load_settings({**PROD, **change})


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"CASE_LLM_PROVIDER": "ollama"}, "CASE_LLM_PROVIDER"),
        ({"CASE_LLM_PROVIDER": "cloudflare"}, "CASE_LLM_API_KEY"),
        ({"CASE_EMBED_PROVIDER": "cloudflare"}, "CASE_LLM_BASE_URL"),
        ({"CASE_LLM_BASE_URL": "http://llm.example/v1"}, "CASE_LLM_BASE_URL"),
        ({"CASE_HUB_URL": "http://localhost:8080/mcp"}, "CASE_HUB_KEY"),
        ({"CASE_HUB_KEY": "k"}, "CASE_HUB_URL"),
        ({"CASE_WEB_ORIGIN": "http://localhost:3000/"}, "CASE_WEB_ORIGIN"),
        ({"CASE_WEB_ORIGIN": "*"}, "CASE_WEB_ORIGIN"),
        ({"CASE_APP_DAILY_NEURONS": "10001"}, "CASE_APP_DAILY_NEURONS"),
        ({"CASE_MAX_PAGES": "0"}, "CASE_MAX_PAGES"),
    ],
)
def test_mistakes_refused(change: dict[str, str], named: str) -> None:
    with pytest.raises(ValidationError, match=named):
        load_settings({**MINIMAL, **change})


def test_asking_can_be_paused_with_a_zero_budget() -> None:
    assert load_settings({**MINIMAL, "CASE_APP_DAILY_NEURONS": "0"}).app_daily_neurons == 0


def test_settings_cannot_be_changed() -> None:
    settings = load_settings(MINIMAL)
    with pytest.raises(ValidationError, match="frozen"):
        settings.env = "prod"


SECRETS = ("db-password", "llm-secret", "hub-secret")


def test_printing_settings_shows_no_secret() -> None:
    settings = load_settings(PROD)
    for shown in (repr(settings), str(settings), settings.model_dump_json(), f"{settings!r}"):
        assert not any(secret in shown for secret in SECRETS)


def test_errors_show_no_value() -> None:
    with pytest.raises(ValidationError) as caught:
        load_settings({**PROD, "CASE_LLM_PROVIDER": "fake", "CASE_TYPO": "typo-secret"})
    assert not any(secret in str(caught.value) for secret in (*SECRETS, "typo-secret"))
    with pytest.raises(ValidationError) as caught:
        load_settings({**PROD, "CASE_LLM_PROVIDER": "fake"})
    assert not any(secret in str(caught.value) for secret in SECRETS)


def test_every_setting_has_a_variable_name() -> None:
    names = {field.alias for field in Settings.model_fields.values()}
    assert all(name == "DATABASE_URL" or str(name).startswith("CASE_") for name in names)
