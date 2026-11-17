"""Typed configuration, loaded from YAML.

A *site* is described declaratively with CSS selectors, so adding a new
competitor to monitor requires no code changes; only a new YAML entry.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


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


class SiteConfig(BaseModel):
    name: str
    enabled: bool = True
    start_urls: list[str] = Field(min_length=1)
    fetcher: Literal["http", "browser"] = "http"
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

    @field_validator("name")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("site name must not be empty")
        return v.strip()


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
        default_factory=lambda: [
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
        ]
    )
    proxies: list[str] = Field(default_factory=list)
    interval_minutes: int = Field(default=60, ge=1)
    sites: list[SiteConfig] = Field(default_factory=list)
    alerts: AlertsConfig = AlertsConfig()

    @model_validator(mode="after")
    def _unique_site_names(self) -> Settings:
        names = [s.name for s in self.sites]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate site names: {sorted(dupes)}")
        return self

    def enabled_sites(self) -> list[SiteConfig]:
        return [s for s in self.sites if s.enabled]


def load_settings(path: str | Path) -> Settings:
    """Load and validate a YAML config file."""
    raw = yaml.safe_load(Path(path).read_text()) or {}
    return Settings.model_validate(raw)
