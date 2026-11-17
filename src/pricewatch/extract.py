"""Selector-driven extraction of products from listing-page HTML."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin

from parsel import Selector

from pricewatch.config import SiteConfig
from pricewatch.parsing import parse_price

log = logging.getLogger(__name__)

_OUT_OF_STOCK = re.compile(
    r"out of stock|sold out|unavailable|not available|no stock|currently unavailable", re.I
)


@dataclass(frozen=True)
class ScrapedItem:
    external_id: str
    name: str
    url: str | None
    price_cents: int | None
    currency: str | None
    in_stock: bool | None
    image_url: str | None = None


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def select_value(node: Selector, selector: str | None) -> str | None:
    """Evaluate ``selector`` relative to ``node`` and return cleaned text.

    Selectors without an explicit ``::text`` / ``::attr()`` default to text,
    joining all descendant text nodes.
    """
    if not selector:
        return None
    if "::" not in selector:
        selector += " ::text"  # the space makes it match descendant text nodes too
    parts = node.css(selector).getall()
    return _clean(" ".join(parts))


def extract_items(html: str, base_url: str, site: SiteConfig) -> list[ScrapedItem]:
    """Extract every product card from one page."""
    sel = site.selectors
    root = Selector(text=html)
    items: list[ScrapedItem] = []

    for card in root.css(sel.item):
        name = select_value(card, sel.name)
        raw_price = select_value(card, sel.price)
        if not name:
            log.debug("%s: skipping card without a name", site.name)
            continue

        parsed = parse_price(
            raw_price, decimal_separator=site.decimal_separator, default_currency=site.currency
        )
        raw_url = select_value(card, sel.url)
        url = urljoin(base_url, raw_url) if raw_url else None
        sku = select_value(card, sel.sku)
        image = select_value(card, sel.image)

        in_stock: bool | None = None
        if sel.availability:
            text = select_value(card, sel.availability) or ""
            in_stock = bool(text) and not _OUT_OF_STOCK.search(text)

        items.append(
            ScrapedItem(
                external_id=sku or url or name,
                name=name,
                url=url,
                price_cents=parsed.cents if parsed else None,
                currency=(parsed.currency if parsed else None) or site.currency,
                in_stock=in_stock,
                image_url=urljoin(base_url, image) if image else None,
            )
        )
    return items


def find_next_page(html: str, base_url: str, site: SiteConfig) -> str | None:
    selector = site.pagination.next_selector
    if not selector:
        return None
    href = select_value(Selector(text=html), selector)
    return urljoin(base_url, href) if href else None
