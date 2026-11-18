"""Typed configuration, loaded from YAML.

A *site* is described declaratively with CSS selectors, so adding a new
competitor to monitor requires no code changes; only a new YAML entry.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from pricewatch.profiles import DEFAULT_USER_AGENTS


def _drop_blank(values: list[str]) -> list[str]:
    """An unset ``${VAR:-}`` expands to ''; treat that as 'no proxy', not a proxy named ''."""
    return [v.strip() for v in values if v and v.strip()]


class Selectors(BaseModel):
    """CSS selectors used to pull fields out of a listing page.

    ``item`` selects each product card on the page. All other selectors are
    evaluated *relative to the card*. They may end with ``::text`` (default)
    or ``::attr(name)`` to choose what to extract.
    """

    item: str
    name: str
    price: str
    url: str | None = None
    sku: str | None = None
    availability: str | None = None
    image: str | None = None


class Pagination(BaseModel):
    """How to walk through multi-page listings."""

    next_selector: str | None = Field(
        default=None,
        description="CSS selector for the 'next page' link (use ::attr(href)).",
    )
    max_pages: int = Field(default=10, ge=1, le=500)


class Unblocker(BaseModel):
    """A managed unblocking/rendering API used as a last resort (ScrapingBee-style).

    ``url_template`` must contain ``{url}``, which is replaced with the
    URL-encoded target. Keep API keys out of the file with ``${ENV_VAR}``.
    """

    url_template: str
    headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("url_template")
    @classmethod
    def _has_placeholder(cls, v: str) -> str:
        if "{url}" not in v:
            raise ValueError("unblocker.url_template must contain {url}")
        return v


class SiteConfig(BaseModel):
    name: str
    enabled: bool = True
    start_urls: list[str] = Field(min_length=1)
    fetcher: Literal["http", "impersonate", "browser", "api", "auto"] = Field(
        default="http",
        description=(
            "http: plain HTTP. impersonate: HTTP with a real browser TLS fingerprint. "
            "browser: headless Chromium. api: managed unblocker. "
            "auto: start cheap and escalate only when blocked."
        ),
    )
    impersonate: str = Field(default="chrome", description="curl_cffi browser profile to mimic.")
    proxies: list[str] = Field(
        default_factory=list, description="Per-site proxies; override the global pool."
    )
    unblocker: Unblocker | None = None
    selectors: Selectors
    pagination: Pagination = Pagination()
    currency: str = "USD"
    decimal_separator: Literal[".", ","] | None = Field(
        default=None, description="Force the decimal separator; auto-detected when omitted."
    )
    delay_seconds: float = Field(default=1.0, ge=0)
    respect_robots: bool = True
    headers: dict[str, str] = Field(default_factory=dict)
    wait_for_selector: str | None = Field(
        default=None, description="(browser fetcher) wait for this selector before reading."
    )
    headless: bool = Field(
        default=True, description="(browser fetcher) set false to run a visible browser window."
    )
    challenge_timeout_seconds: float = Field(
        default=20.0,
        ge=0,
        description="(browser fetcher) how long to wait for a JS challenge to resolve itself.",
    )

    @field_validator("name")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("site name must not be empty")
        return v.strip()

    @field_validator("proxies")
    @classmethod
    def _clean_proxies(cls, v: list[str]) -> list[str]:
        return _drop_blank(v)

    @model_validator(mode="after")
    def _api_needs_unblocker(self) -> SiteConfig:
        if self.fetcher == "api" and self.unblocker is None:
            raise ValueError("fetcher 'api' requires an 'unblocker' section")
        return self


class AlertRules(BaseModel):
    """When does a price change deserve a notification?"""

    min_change_pct: float = Field(default=5.0, ge=0)
    min_change_abs: float = Field(default=0.0, ge=0)
    notify_on: set[Literal["drop", "increase", "new", "back_in_stock", "out_of_stock"]] = {
        "drop",
        "increase",
        "back_in_stock",
    }


class SlackChannel(BaseModel):
    type: Literal["slack"] = "slack"
    webhook_url: str


class WebhookChannel(BaseModel):
    type: Literal["webhook"] = "webhook"
    url: str
    headers: dict[str, str] = Field(default_factory=dict)


class EmailChannel(BaseModel):
    type: Literal["email"] = "email"
    smtp_host: str
    smtp_port: int = 587
    username: str | None = None
    password: str | None = None
    sender: str
    recipients: list[str] = Field(min_length=1)
    use_tls: bool = True


class ConsoleChannel(BaseModel):
    type: Literal["console"] = "console"


Channel = SlackChannel | WebhookChannel | EmailChannel | ConsoleChannel


class AlertsConfig(BaseModel):
    rules: AlertRules = AlertRules()
    channels: list[Channel] = Field(default_factory=lambda: [ConsoleChannel()])


class Settings(BaseModel):
    database_url: str = "sqlite:///data/pricewatch.db"
    user_agents: list[str] = Field(
        default_factory=lambda: list(DEFAULT_USER_AGENTS),
        description="User agents to rotate through; matching browser headers are generated.",
    )
    proxies: list[str] = Field(default_factory=list)
    browser_state_dir: str = Field(
        default="data/browser_state",
        description="Where the browser fetcher keeps cookies between runs.",
    )
    interval_minutes: int = Field(default=60, ge=1)
    sites: list[SiteConfig] = Field(default_factory=list)
    alerts: AlertsConfig = AlertsConfig()

    @field_validator("proxies")
    @classmethod
    def _clean_proxies(cls, v: list[str]) -> list[str]:
        return _drop_blank(v)

    @model_validator(mode="after")
    def _unique_site_names(self) -> Settings:
        names = [s.name for s in self.sites]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate site names: {sorted(dupes)}")
        return self

    def enabled_sites(self) -> list[SiteConfig]:
        return [s for s in self.sites if s.enabled]


_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(value: Any, env: dict[str, str] | None = None) -> Any:
    """Recursively replace ``${VAR}`` / ``${VAR:-default}`` in string values.

    Keeps secrets (proxy credentials, webhook URLs, API keys) out of the YAML.
    A reference to an unset variable with no default is an error, not an empty string.
    """
    env = os.environ if env is None else env
    if isinstance(value, str):

        def repl(m: re.Match[str]) -> str:
            name, default = m.group(1), m.group(2)
            if name in env:
                return env[name]
            if default is not None:
                return default
            raise ValueError(f"environment variable {name} is not set (referenced in config)")

        return _ENV_REF.sub(repl, value)
    if isinstance(value, list):
        return [expand_env(v, env) for v in value]
    if isinstance(value, dict):
        return {k: expand_env(v, env) for k, v in value.items()}
    return value


def load_settings(path: str | Path) -> Settings:
    """Load and validate a YAML config file (expanding ``${ENV}`` references)."""
    raw = yaml.safe_load(Path(path).read_text()) or {}
    return Settings.model_validate(expand_env(raw))
