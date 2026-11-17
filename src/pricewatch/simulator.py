"""A tiny mock shop whose prices change on demand.

Real shops rarely change prices while you watch, which makes demos and
end-to-end tests dull. This app serves a paginated catalogue in the same shape
as a typical store and lets you mutate it with ``POST /admin/tick``.

Run it with ``pricewatch simulate`` or mount ``create_app()`` in tests.
"""

from __future__ import annotations

import html
import random
import threading
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

PAGE_SIZE = 10

ADJECTIVES = ["Compact", "Pro", "Ultra", "Eco", "Smart", "Classic", "Turbo", "Mini"]
NOUNS = ["Kettle", "Headphones", "Backpack", "Monitor", "Keyboard", "Lamp", "Blender", "Router"]


@dataclass
class Item:
    sku: str
    name: str
    price_cents: int
    in_stock: bool


class ShopState:
    def __init__(self, n_products: int = 40, seed: int = 7) -> None:
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self.items = [
            Item(
                sku=f"SKU-{i:04d}",
                name=f"{self._rng.choice(ADJECTIVES)} {self._rng.choice(NOUNS)} {i}",
                price_cents=self._rng.randrange(1500, 30000, 50),
                in_stock=True,
            )
            for i in range(1, n_products + 1)
        ]

    def tick(self, drops: int = 3, increases: int = 2, stock_flips: int = 1) -> dict:
        """Randomly mutate the catalogue; returns what changed."""
        with self._lock:
            total = min(len(self.items), drops + increases + stock_flips)
            picks = self._rng.sample(self.items, total)
            log: dict[str, list[str]] = {"drops": [], "increases": [], "stock": []}
            for item in picks[:drops]:
                item.price_cents = int(item.price_cents * self._rng.uniform(0.70, 0.92)) // 10 * 10
                log["drops"].append(item.sku)
            for item in picks[drops : drops + increases]:
                item.price_cents = int(item.price_cents * self._rng.uniform(1.05, 1.20)) // 10 * 10
                log["increases"].append(item.sku)
            for item in picks[drops + increases :]:
                item.in_stock = not item.in_stock
                log["stock"].append(item.sku)
            return log

    def page(self, n: int) -> list[Item]:
        with self._lock:
            start = (n - 1) * PAGE_SIZE
            return [Item(**vars(i)) for i in self.items[start : start + PAGE_SIZE]]

    @property
    def pages(self) -> int:
        return -(-len(self.items) // PAGE_SIZE)


def create_app(n_products: int = 40, seed: int = 7) -> FastAPI:
    state = ShopState(n_products, seed)
    app = FastAPI(title="pricewatch mock shop", docs_url=None, redoc_url=None)
    app.state.shop = state

    @app.get("/robots.txt", response_class=HTMLResponse)
    def robots() -> str:
        return "User-agent: *\nAllow: /\n"

    @app.get("/shop", response_class=HTMLResponse)
    def shop(page: int = 1) -> str:
        cards = []
        for it in state.page(page):
            stock = "In stock" if it.in_stock else "Sold out"
            hide_price = not it.in_stock and it.sku.endswith("0")  # some shops hide it
            price = "" if hide_price else f"${it.price_cents / 100:,.2f}"
            cards.append(
                f'<div class="product" data-sku="{it.sku}">'
                f'<a class="title" href="/item/{it.sku}">{html.escape(it.name)}</a>'
                f'<span class="sku">{it.sku}</span>'
                f'<span class="price">{price}</span>'
                f'<span class="stock">{stock}</span></div>'
            )
        nxt = f'<a rel="next" href="/shop?page={page + 1}">Next</a>' if page < state.pages else ""
        return f"<html><body><h1>Mock Shop</h1>{''.join(cards)}<nav>{nxt}</nav></body></html>"

    @app.post("/admin/tick")
    def tick(drops: int = 3, increases: int = 2, stock_flips: int = 1) -> dict:
        return state.tick(drops, increases, stock_flips)

    return app
