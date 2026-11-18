"""Headless-Chromium fetcher for JavaScript-rendered pages and JS challenges.

Use it when plain HTTP (even with a browser TLS fingerprint) is not enough:

* the catalogue is rendered client-side, or
* the site serves an interstitial that a real browser clears on its own
  (a "checking your browser" page that sets a cookie and reloads).

Stealth measures are intentionally modest and honest: hide the automation flag,
use a realistic context (UA, viewport, locale, timezone), pace requests, and
persist cookies between runs so a cleared challenge is reused rather than
re-triggered. It does not solve CAPTCHAs; if a CAPTCHA remains after the
challenge window, :class:`BlockedError` is raised.

Requires the ``browser`` extra and ``playwright install chromium``.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlsplit

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.base import BlockedByRobots, BlockedError, FetchError, FetchResult
from pricewatch.fetchers.blocks import detect_block
from pricewatch.fetchers.http import HttpFetcher
from pricewatch.profiles import headers_for

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "fetcher 'browser' needs Playwright. Install it with: "
        "pip install 'pricewatch[browser]' && playwright install chromium"
    ) from exc

log = logging.getLogger(__name__)

# Runs before any page script. Removes the most common automation tells.
_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
if (!window.chrome) { window.chrome = { runtime: {} }; }
"""

_VIEWPORTS = [(1366, 768), (1440, 900), (1536, 864), (1920, 1080)]


def _proxy_settings(proxy: str) -> dict[str, str]:
    parts = urlsplit(proxy)
    cfg = {"server": f"{parts.scheme}://{parts.hostname}:{parts.port}"}
    if parts.username:
        cfg["username"] = unquote(parts.username)
        cfg["password"] = unquote(parts.password or "")
    return cfg


class BrowserFetcher:
    def __init__(
        self,
        site: SiteConfig,
        settings: Settings,
        *,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.site = site
        self._settings = settings
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._pw = None
        self._browser = None
        self._context = None
        self._last_request_at = 0.0
        self._robots = HttpFetcher(site, settings)  # reuse robots.txt parsing and caching
        slug = re.sub(r"[^a-z0-9_-]+", "_", site.name.lower())
        self._state_path = Path(settings.browser_state_dir) / f"{slug}.json"

    # -- lifecycle ----------------------------------------------------------

    def _ensure_started(self) -> None:
        if self._context is not None:
            return
        pool = self.site.proxies or self._settings.proxies
        user_agent = self._settings.user_agents[0]
        width, height = self._rng.choice(_VIEWPORTS)

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self.site.headless,
            args=["--disable-blink-features=AutomationControlled"],
            proxy=_proxy_settings(self._rng.choice(pool)) if pool else None,
        )
        extra = {
            k: v
            for k, v in headers_for(user_agent).items()
            if k.lower() in {"accept-language"}
        }
        self._context = self._browser.new_context(
            user_agent=user_agent,
            viewport={"width": width, "height": height},
            locale="en-US",
            timezone_id="America/New_York",
            extra_http_headers={**extra, **self.site.headers},
            storage_state=str(self._state_path) if self._state_path.exists() else None,
        )
        self._context.add_init_script(_STEALTH_JS)

    def close(self) -> None:
        try:
            if self._context is not None:
                self._state_path.parent.mkdir(parents=True, exist_ok=True)
                self._context.storage_state(path=str(self._state_path))
                self._context.close()
            if self._browser is not None:
                self._browser.close()
            if self._pw is not None:
                self._pw.stop()
        except PlaywrightError as exc:  # pragma: no cover - best-effort cleanup
            log.warning("%s: error closing browser: %s", self.site.name, exc)
        finally:
            self._context = self._browser = self._pw = None
            self._robots.close()

    # -- fetching -----------------------------------------------------------

    def fetch(self, url: str) -> FetchResult:
        if self.site.respect_robots and not self._robots._allowed_by_robots(url):
            raise BlockedByRobots(f"robots.txt disallows {url}")

        self._ensure_started()
        self._throttle()
        page = self._context.new_page()
        try:
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            except (PlaywrightTimeout, PlaywrightError) as exc:
                raise FetchError(f"browser failed to load {url}: {exc}") from exc

            status = response.status if response else 200
            status = self._await_challenge(page, status)

            if self.site.wait_for_selector:
                try:
                    page.wait_for_selector(self.site.wait_for_selector, timeout=15_000)
                except PlaywrightTimeout:
                    log.warning("%s: selector %r never appeared on %s",
                                self.site.name, self.site.wait_for_selector, url)

            self._humanise(page)
            html = page.content()

            block = detect_block(status, html)
            if block is not None:
                raise BlockedError(f"browser blocked on {url} ({block})", reason=block.kind)
            if status >= 400:
                raise FetchError(f"HTTP {status} for {url}")
            return FetchResult(url=url, final_url=page.url, status=status, text=html)
        finally:
            page.close()

    def _await_challenge(self, page, status: int) -> int:
        """Give a real browser time to clear an interstitial; return the effective status.

        A challenge page is recognised by its content. Once it disappears we
        treat the page as a normal 200 (the original 403/503 belonged to the
        interstitial). An error status with no challenge wording is a genuine
        error and is returned unchanged.
        """
        deadline = time.monotonic() + self.site.challenge_timeout_seconds
        saw_challenge = False
        while True:
            try:
                challenged = detect_block(200, page.content()) is not None
            except PlaywrightError:  # page is mid-navigation (e.g. challenge reload)
                challenged = True
            if challenged:
                saw_challenge = True
            elif saw_challenge or status < 400:
                return 200
            else:
                return status
            if time.monotonic() >= deadline:
                return status if status >= 400 else 403
            log.info("%s: waiting for challenge to resolve...", self.site.name)
            page.wait_for_timeout(1000)

    def _humanise(self, page) -> None:
        """A little scrolling and idle time: pages that lazy-load need it anyway."""
        try:
            page.mouse.move(self._rng.randint(100, 600), self._rng.randint(100, 400))
            page.evaluate("window.scrollBy(0, document.body.scrollHeight / 2)")
            page.wait_for_timeout(int(self._rng.uniform(250, 700)))
        except PlaywrightError:
            pass

    def _throttle(self) -> None:
        base = self.site.delay_seconds
        if base <= 0:
            return
        wait = base * (1 + self._rng.random() * 0.5)
        elapsed = time.monotonic() - self._last_request_at
        if self._last_request_at and elapsed < wait:
            self._sleep(wait - elapsed)
        self._last_request_at = time.monotonic()
