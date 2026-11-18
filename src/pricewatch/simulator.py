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
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

Protection = Literal["none", "js_challenge", "block_all"]

# Mimics a "checking your browser" interstitial: plain HTTP clients see only this
# page; a real browser runs the script, gets a cookie, reloads, and is let through.
_JS_CHALLENGE_PAGE = """<!doctype html><html><head><title>Just a moment...</title></head>
<body><h1>Checking your browser before accessing the site</h1>
<script>setTimeout(function () {
  document.cookie = "pw_ok=1; path=/"; location.reload();
}, 1200);</script></body></html>"""

_BLOCK_PAGE = "<html><head><title>Access Denied</title></head><body>Blocked.</body></html>"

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


def create_app(
    n_products: int = 40, seed: int = 7, protection: Protection = "none"
) -> FastAPI:
    """Build the mock shop.

    ``protection`` simulates bot defences on ``/shop``:

    * ``none``: open.
    * ``js_challenge``: 503 interstitial until the client runs JS and returns a cookie.
    * ``block_all``: always 403 (a wall no fetcher tier can pass).
    """
    state = ShopState(n_products, seed)
    app = FastAPI(title="pricewatch mock shop", docs_url=None, redoc_url=None)
    app.state.shop = state

    @app.get("/robots.txt", response_class=HTMLResponse)
    def robots() -> str:
        return "User-agent: *\nAllow: /\n"

    @app.get("/shop", response_class=HTMLResponse)
    def shop(request: Request, page: int = 1):
        if protection == "block_all":
            return HTMLResponse(_BLOCK_PAGE, status_code=403)
        if protection == "js_challenge" and request.cookies.get("pw_ok") != "1":
            return HTMLResponse(_JS_CHALLENGE_PAGE, status_code=503)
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
        body = f"<html><body><h1>Mock Shop</h1>{''.join(cards)}<nav>{nxt}</nav></body></html>"
        return HTMLResponse(body)

    @app.post("/admin/tick")
    def tick(drops: int = 3, increases: int = 2, stock_flips: int = 1) -> dict:
        return state.tick(drops, increases, stock_flips)

    return app
