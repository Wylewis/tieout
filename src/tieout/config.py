"""Runtime settings, read from the environment and an optional `.env` file."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from tieout.errors import ConfigError

# "Name contact@domain.tld": SEC asks for a company/person name plus an email address.
_USER_AGENT_RE = re.compile(r"\S+.*\s\S+@\S+\.\S+")


class Settings(BaseSettings):
    """All knobs in one place. Field names double as constructor keywords in tests."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
    )

    sec_user_agent: str | None = Field(
        default=None,
        validation_alias=AliasChoices("SEC_USER_AGENT", "sec_user_agent"),
        description="'Name email' declared to SEC on every request.",
    )
    cache_dir: Path = Field(
        default=Path(".cache/tieout"),
        validation_alias=AliasChoices("TIEOUT_CACHE_DIR", "cache_dir"),
    )
    offline: bool = Field(
        default=False,
        validation_alias=AliasChoices("TIEOUT_OFFLINE", "offline"),
        description="Never touch the network; a cache miss raises.",
    )
    sec_max_rps: float = Field(
        default=8.0,
        gt=0,
        le=10,  # SEC fair-access policy: at most 10 requests per second per user
        validation_alias=AliasChoices("TIEOUT_SEC_MAX_RPS", "sec_max_rps"),
    )

    def require_user_agent(self) -> str:
        """Return the declared User-Agent or explain how to set one."""
        ua = (self.sec_user_agent or "").strip()
        if not _USER_AGENT_RE.fullmatch(ua):
            msg = (
                "SEC_USER_AGENT is missing or malformed. SEC requires a name and a contact "
                "email, e.g. SEC_USER_AGENT='TieOut/0.1 Jane Doe jane@example.com' in .env. "
                "See https://www.sec.gov/os/accessing-edgar-data"
            )
            raise ConfigError(msg)
        return ua


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, read once."""
    return Settings()
