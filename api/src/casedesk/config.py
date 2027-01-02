"""Settings, read once from the environment. Anything unknown or unsafe is refused."""

from collections.abc import Mapping
from typing import Literal, Self
from urllib.parse import parse_qs

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from casedesk.llm.pricing import PRICES


def _variable(field: str) -> str:
    return "DATABASE_URL" if field == "database_url" else f"CASE_{field.upper()}"


class Settings(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, alias_generator=_variable
    )

    database_url: SecretStr
    env: Literal["dev", "test", "prod"] = "dev"
    commit: str | None = None  # which version of the code this is
    # Compared exactly with the browser's Origin header, so no path or trailing slash.
    web_origin: str = Field("http://localhost:3000", pattern=r"^https?://[^/\s*]+$")
    jwks_url: str = Field(default_factory=lambda data: f"{data['web_origin']}/api/auth/jwks")

    llm_provider: Literal["fake", "cloudflare"] = "fake"
    llm_base_url: str | None = Field(None, pattern=r"^https://")
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None
    embed_provider: Literal["fake", "ollama", "cloudflare"] = "fake"
    embed_model: str = "bge-m3"

    hub_url: str | None = Field(None, pattern=r"^https?://\S+/mcp$")
    hub_key: SecretStr | None = None

    # The provider's free allowance is 10,000 a day; 0 pauses asking.
    app_daily_neurons: int = Field(9000, ge=0, le=10_000)
    max_file_mb: int = Field(20, gt=0)
    max_pages: int = Field(500, gt=0)
    log_level: Literal["debug", "info", "warning", "error"] = "info"

    @model_validator(mode="after")
    def _check_combinations(self) -> Self:
        needed: set[str] = set()
        if self.llm_provider == "cloudflare":
            needed |= {"llm_base_url", "llm_model", "llm_api_key"}
        if self.embed_provider == "cloudflare":
            needed |= {"llm_base_url", "llm_api_key"}
        if self.hub_url or self.hub_key:
            needed |= {"hub_url", "hub_key"}
        problems = [f"{_variable(f)} is required" for f in sorted(needed) if not getattr(self, f)]
        if self.env == "prod":
            problems += self._production_problems()
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def _production_problems(self) -> list[str]:
        problems = [
            f"{_variable(field)} must be cloudflare in production"
            for field in ("llm_provider", "embed_provider")
            if getattr(self, field) != "cloudflare"
        ]
        problems += [
            f"{_variable(field)} must use https in production"
            for field in ("web_origin", "jwks_url", "hub_url")
            if not (getattr(self, field) or "https://").startswith("https://")
        ]
        if self.llm_model and self.llm_model not in PRICES:
            problems.append("CASE_LLM_MODEL has no price, so the budget can't be kept")
        query = self.database_url.get_secret_value().partition("?")[2]
        if parse_qs(query).get("sslmode") != ["require"]:
            problems.append("DATABASE_URL must set sslmode=require in production")
        return problems


_KNOWN = {_variable(field) for field in Settings.model_fields}


def load_settings(env: Mapping[str, str]) -> Settings:
    """An empty known variable counts as not set; an unknown CASE_ variable is an error."""
    return Settings.model_validate(
        {
            name: value
            for name, value in env.items()
            if (name in _KNOWN and value) or (name.startswith("CASE_") and name not in _KNOWN)
        }
    )
