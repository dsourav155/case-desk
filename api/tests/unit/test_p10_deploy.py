"""The settings files of the two hosts. They are public, so they hold no secrets."""

import json
import re
from pathlib import Path

from casedesk.config import load_settings

ROOT = Path(__file__).parents[3]
RENDER = "\n".join(
    line for line in (ROOT / "render.yaml").read_text().splitlines() if line.strip()[:1] != "#"
)
VERCEL = json.loads((ROOT / "web/vercel.json").read_text())
PACKAGE = json.loads((ROOT / "web/package.json").read_text())
# Each variable is either asked for by the dashboard or written out.
ASKED = set(re.findall(r"- key: (\w+)\n\s+sync: false", RENDER))
WRITTEN = dict(re.findall(r'- key: (\w+)\n\s+value: "?([^"\n]+)', RENDER))


def test_secrets_are_asked_for_and_never_written() -> None:
    secret = {"DATABASE_URL", "MIGRATION_DATABASE_URL", "CASE_LLM_API_KEY", "CASE_HUB_KEY"}
    assert secret <= ASKED
    # These two are not secret, but they name the owner's account and the finished address.
    assert ASKED - secret == {"CASE_LLM_BASE_URL", "CASE_WEB_ORIGIN"}
    assert RENDER.count("- key:") == len(ASKED) + len(WRITTEN)


def test_the_api_accepts_these_settings() -> None:
    typed_in = {
        "DATABASE_URL": "postgresql://example.com/db?sslmode=require",
        "CASE_LLM_API_KEY": "k",
        "CASE_LLM_BASE_URL": "https://example.com/v1",
        "CASE_HUB_KEY": "k",
        "CASE_WEB_ORIGIN": "https://not-set-yet.invalid",
    }
    settings = load_settings(WRITTEN | typed_in)
    assert settings.env == "prod"
    assert settings.hub_url
    # The stand-in address can never belong to anyone, so no one else's sign-ins are trusted.
    assert settings.jwks_url == "https://not-set-yet.invalid/api/auth/jwks"


def test_the_api_is_free_and_waits_to_be_deployed() -> None:
    assert re.findall(r"plan: (\S+)", RENDER) == ["free"]
    assert 'autoDeployTrigger: "off"' in RENDER
    assert "region: virginia" in RENDER  # next to the database
    assert "healthCheckPath: /health" in RENDER
    assert "disk:" not in RENDER
    assert "databases:" not in RENDER


def test_the_web_app_waits_to_be_deployed_too() -> None:
    assert VERCEL["git"] == {"deploymentEnabled": False}
    assert VERCEL["regions"] == ["iad1"]  # next to the database
    assert "env" not in VERCEL


def test_the_web_app_is_built_with_the_versions_we_test() -> None:
    assert (
        VERCEL["installCommand"]
        == f"npx --yes {PACKAGE['packageManager']} install --frozen-lockfile"
    )
    node = (ROOT / "web/.nvmrc").read_text().strip()
    assert PACKAGE["engines"]["node"] == f"{node}.x"
