"""Response models for the JSON API (prices are returned as decimals, not cents)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


def to_money(cents: int | None) -> float | None:
    return None if cents is None else cents / 100


class ProductOut(BaseModel):
    id: int
    site: str
    name: str
    url: str | None
    image_url: str | None
    currency: str | None
    price: float | None
    in_stock: bool | None
    first_seen_at: datetime
    last_seen_at: datetime
    last_changed_at: datetime


class PricePointOut(BaseModel):
    observed_at: datetime
    price: float | None
    in_stock: bool | None


class PriceSummary(BaseModel):
    current: float | None
    lowest: float | None
    highest: float | None
    first: float | None
    change_since_first_pct: float | None


class HistoryOut(BaseModel):
    product: ProductOut
    summary: PriceSummary
    points: list[PricePointOut]


class ChangeOut(BaseModel):
    id: int
    created_at: datetime
    kind: str
    product_id: int
    product_name: str
    site: str
    currency: str | None
    old_price: float | None
    new_price: float | None
    pct: float | None
    notified: bool


class RunOut(BaseModel):
    id: int
    site: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    pages: int
    items_found: int
    changes: int
    errors: list[str]
    warnings: list[str]


class SiteStats(BaseModel):
    site: str
    products: int
    last_status: str | None
    last_run_at: datetime | None
    last_items: int | None


class StatsOut(BaseModel):
    products: int
    window_hours: int
    changes: dict[str, int]  # event counts by kind within the window
    sites: list[SiteStats]
    generated_at: datetime
