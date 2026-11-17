from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pricewatch.models import ChangeEvent

_SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "JPY": "¥"}

_VERBS = {
    "new": "New listing",
    "drop": "Price drop",
    "increase": "Price increase",
    "back_in_stock": "Back in stock",
    "out_of_stock": "Out of stock",
}


def format_money(cents: int | None, currency: str | None) -> str:
    if cents is None:
        return "n/a"
    symbol = _SYMBOLS.get((currency or "").upper())
    amount = f"{cents / 100:,.2f}"
    if symbol:
        return f"{symbol}{amount}"
    return f"{amount} {currency}".strip()


@dataclass(frozen=True)
class Alert:
    """A change worth telling a human about, flattened for rendering."""

    kind: str
    site: str
    product_name: str
    product_url: str | None
    currency: str | None
    old_price_cents: int | None
    new_price_cents: int | None
    pct: float | None

    @classmethod
    def from_event(cls, event: ChangeEvent) -> Alert:
        p = event.product
        return cls(
            kind=event.kind,
            site=p.site,
            product_name=p.name,
            product_url=p.url,
            currency=p.currency,
            old_price_cents=event.old_price_cents,
            new_price_cents=event.new_price_cents,
            pct=event.pct,
        )

    @property
    def headline(self) -> str:
        return _VERBS.get(self.kind, self.kind)

    def one_line(self) -> str:
        new = format_money(self.new_price_cents, self.currency)
        if self.kind in {"drop", "increase"}:
            old = format_money(self.old_price_cents, self.currency)
            pct = f" ({self.pct:+.1f}%)" if self.pct is not None else ""
            detail = f"{old} -> {new}{pct}"
        else:
            detail = new
        return f"[{self.site}] {self.headline}: {self.product_name} - {detail}"

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "site": self.site,
            "product": self.product_name,
            "url": self.product_url,
            "currency": self.currency,
            "old_price": None if self.old_price_cents is None else self.old_price_cents / 100,
            "new_price": None if self.new_price_cents is None else self.new_price_cents / 100,
            "change_pct": self.pct,
        }


class Notifier(Protocol):
    name: str

    def send(self, alerts: list[Alert]) -> None:
        """Deliver a digest. Raise on failure; the dispatcher isolates errors."""
        ...
