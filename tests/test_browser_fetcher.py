"""Integration tests: real headless Chromium against a local protected mock shop.

Skipped automatically when Playwright or its Chromium build is unavailable.
"""

import socket
import threading
import time

import httpx
import pytest
import uvicorn

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from pricewatch.config import Settings, SiteConfig  # noqa: E402
from pricewatch.crawler import crawl_site  # noqa: E402
from pricewatch.fetchers import BlockedError, HttpFetcher  # noqa: E402
from pricewatch.fetchers.browser import BrowserFetcher  # noqa: E402
from pricewatch.simulator import create_app  # noqa: E402


def _chromium_available() -> bool:
    try:
        with sync_playwright() as pw:
            pw.chromium.launch().close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _chromium_available(), reason="Chromium not installed")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def serve():
    servers = []

    def start(protection: str) -> str:
        port = free_port()
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(n_products=15, protection=protection),
                port=port,
                log_level="error",
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/robots.txt")
                break
            except httpx.TransportError:
                time.sleep(0.05)
        servers.append((server, thread))
        return f"http://127.0.0.1:{port}"

    yield start
    for server, thread in servers:
        server.should_exit = True
        thread.join(timeout=5)


def site_for(base: str, **extra) -> SiteConfig:
    return SiteConfig.model_validate(
        {
            "name": "protected",
            "start_urls": [f"{base}/shop"],
            "delay_seconds": 0,
            "respect_robots": False,
            "challenge_timeout_seconds": 10,
            "selectors": {
                "item": ".product",
                "name": "a.title",
                "price": ".price",
                "sku": ".sku",
                "url": "a.title::attr(href)",
            },
            "pagination": {"next_selector": "a[rel=next]::attr(href)", "max_pages": 5},
            **extra,
        }
    )


def settings_for(tmp_path) -> Settings:
    return Settings(browser_state_dir=str(tmp_path / "state"))


def test_plain_http_is_stopped_by_the_js_challenge(serve):
    base = serve("js_challenge")
    site = site_for(base)
    fetcher = HttpFetcher(site, Settings(), max_retries=1, sleep=lambda _: None)
    with pytest.raises(BlockedError):
        fetcher.fetch(f"{base}/shop")


def test_browser_clears_the_js_challenge_and_scrapes_all_pages(serve, tmp_path):
    base = serve("js_challenge")
    site = site_for(base, fetcher="browser")
    fetcher = BrowserFetcher(site, settings_for(tmp_path))
    try:
        result = crawl_site(site, fetcher)
    finally:
        fetcher.close()
    assert result.ok, result.errors
    assert len(result.items) == 15 and result.pages == 2


def test_browser_persists_cookies_so_next_run_skips_the_challenge(serve, tmp_path):
    base = serve("js_challenge")
    site = site_for(base, fetcher="browser")
    settings = settings_for(tmp_path)

    first = BrowserFetcher(site, settings)
    first.fetch(f"{base}/shop")
    first.close()
    assert (tmp_path / "state" / "protected.json").exists()

    second = BrowserFetcher(site, settings)
    started = time.monotonic()
    page = second.fetch(f"{base}/shop")
    elapsed = time.monotonic() - started
    second.close()
    assert "Mock Shop" in page.text
    assert elapsed < 1.2  # no ~1.2s challenge wait this time


def test_browser_raises_blocked_error_on_a_hard_wall(serve, tmp_path):
    base = serve("block_all")
    site = site_for(base, fetcher="browser", challenge_timeout_seconds=1)
    fetcher = BrowserFetcher(site, settings_for(tmp_path))
    try:
        with pytest.raises(BlockedError):
            fetcher.fetch(f"{base}/shop")
    finally:
        fetcher.close()


def test_automation_flag_is_hidden(serve, tmp_path):
    base = serve("none")
    fetcher = BrowserFetcher(site_for(base, fetcher="browser"), settings_for(tmp_path))
    try:
        fetcher._ensure_started()
        page = fetcher._context.new_page()
        page.goto(f"{base}/shop")
        assert page.evaluate("navigator.webdriver") in (None, False)
        page.close()
    finally:
        fetcher.close()


def test_auto_mode_escalates_to_the_browser_through_a_full_run(serve, tmp_path, session_factory):
    from sqlalchemy import select

    from pricewatch.models import Product, Run
    from pricewatch.runner import run_site

    base = serve("js_challenge")
    cfg = site_for(base, fetcher="auto").model_dump()
    settings = Settings.model_validate(
        {"sites": [cfg], "browser_state_dir": str(tmp_path / "state")}
    )
    summary = run_site(settings.sites[0], settings, session_factory)

    assert summary.status == "ok", summary.errors
    assert summary.items == 15 and summary.pages == 2
    with session_factory() as s:
        assert len(s.scalars(select(Product)).all()) == 15
        assert s.scalars(select(Run)).one().status == "ok"


def test_auto_mode_reports_a_clean_failure_on_a_hard_wall(serve, tmp_path, session_factory):
    from sqlalchemy import select

    from pricewatch.models import Run
    from pricewatch.runner import run_site

    base = serve("block_all")
    cfg = site_for(base, fetcher="auto", challenge_timeout_seconds=1).model_dump()
    settings = Settings.model_validate(
        {"sites": [cfg], "browser_state_dir": str(tmp_path / "state")}
    )
    summary = run_site(settings.sites[0], settings, session_factory)

    assert summary.status == "failed" and summary.items == 0
    assert "tried tiers" in summary.errors[0]
    with session_factory() as s:
        assert s.scalars(select(Run)).one().status == "failed"
