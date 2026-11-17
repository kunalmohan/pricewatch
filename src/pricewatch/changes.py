"""Pure change-detection logic: compare a fresh observation to what we knew."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ChangeKind(StrEnum):
    NEW = "new"
    DROP = "drop"
    INCREASE = "increase"
    BACK_IN_STOCK = "back_in_stock"
    OUT_OF_STOCK = "out_of_stock"


@dataclass(frozen=True)
class Change:
    kind: ChangeKind
    old_price_cents: int | None
    new_price_cents: int | None

    @property
    def delta_cents(self) -> int | None:
        if self.old_price_cents is None or self.new_price_cents is None:
            return None
        return self.new_price_cents - self.old_price_cents

    @property
    def pct(self) -> float | None:
        """Signed percentage change (negative for a drop)."""
        if self.delta_cents is None or not self.old_price_cents:
            return None
        return round(self.delta_cents / self.old_price_cents * 100, 2)


def detect_changes(
    *,
    is_new: bool,
    prev_price_cents: int | None,
    prev_in_stock: bool | None,
    new_price_cents: int | None,
    new_in_stock: bool | None,
) -> list[Change]:
    """Return the events implied by moving from the previous state to the new one.

    A missing (unparseable) new price never produces an event: sites often hide
    the price when an item is out of stock, and that is not a price change.
    """
    if is_new:
        return [Change(ChangeKind.NEW, None, new_price_cents)]

    changes: list[Change] = []

    if (
        prev_price_cents is not None
        and new_price_cents is not None
        and new_price_cents != prev_price_cents
    ):
        kind = ChangeKind.DROP if new_price_cents < prev_price_cents else ChangeKind.INCREASE
        changes.append(Change(kind, prev_price_cents, new_price_cents))

    if new_in_stock is not None and prev_in_stock is not None and new_in_stock != prev_in_stock:
        kind = ChangeKind.BACK_IN_STOCK if new_in_stock else ChangeKind.OUT_OF_STOCK
        changes.append(Change(kind, prev_price_cents, new_price_cents or prev_price_cents))

    return changes
