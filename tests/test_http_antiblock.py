import httpx
import pytest
import respx

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers import BlockedError, HttpFetcher
from pricewatch.profiles import DEFAULT_USER_AGENTS, headers_for

URL = "https://shop.test/items"
CHALLENGE = "<html><head><title>Just a moment...</title></head></html>"


def make(delay=0, settings=None, site_extra=None, **kw):
    site = SiteConfig.model_validate(
        {
            "name": "shop",
            "start_urls": [URL],
            "selectors": {"item": ".p", "name": ".n", "price": ".c"},
            "delay_seconds": delay,
            "respect_robots": False,
            **(site_extra or {}),
        }
    )
    sleeps: list[float] = []
    fetcher = HttpFetcher(site, settings or Settings(), sleep=sleeps.append, **kw)
    return fetcher, sleeps


@respx.mock
def test_challenge_page_served_as_200_is_treated_as_a_block_then_recovers():
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(200, text=CHALLENGE), httpx.Response(200, text="<p>real</p>")]
    )
    fetcher, _ = make()
    assert fetcher.fetch(URL).text == "<p>real</p>"
    assert route.call_count == 2


@respx.mock
def test_persistent_block_raises_blocked_error_with_reason():
    respx.get(URL).respond(403, text=CHALLENGE)
    fetcher, _ = make(max_retries=2)
    with pytest.raises(BlockedError) as exc:
        fetcher.fetch(URL)
    assert exc.value.reason == "cloudflare_challenge"


@respx.mock
def test_plain_403_is_retried_as_a_block():
    route = respx.get(URL).mock(side_effect=[httpx.Response(403), httpx.Response(200, text="ok")])
    fetcher, _ = make()
    assert fetcher.fetch(URL).text == "ok"
    assert route.call_count == 2


@respx.mock
def test_server_errors_still_raise_plain_fetch_error_not_blocked():
    from pricewatch.fetchers import FetchError

    respx.get(URL).respond(500)
    fetcher, _ = make(max_retries=1)
    with pytest.raises(FetchError) as exc:
        fetcher.fetch(URL)
    assert not isinstance(exc.value, BlockedError)


@respx.mock
def test_delay_widens_after_blocks_even_when_configured_zero_and_relaxes_after_success():
    respx.get(URL).mock(
        side_effect=[httpx.Response(429), httpx.Response(429), httpx.Response(200, text="ok")]
    )
    fetcher, sleeps = make(delay=0)
    fetcher.fetch(URL)
    assert fetcher._slowdown == 2.0  # 4x after two blocks, halved on success
    assert any(s >= 1.0 for s in sleeps)  # the throttle kicked in despite delay_seconds: 0


@respx.mock
def test_chrome_profile_sends_consistent_client_hints():
    seen = {}

    def handler(request):
        seen.update(request.headers)
        return httpx.Response(200, text="ok")

    respx.get(URL).mock(side_effect=handler)
    settings = Settings(user_agents=[DEFAULT_USER_AGENTS[0]])  # Chrome on macOS
    make(settings=settings)[0].fetch(URL)
    assert "Chrome/" in seen["user-agent"]
    assert seen["sec-ch-ua-platform"] == '"macOS"'
    assert seen["sec-fetch-mode"] == "navigate"


def test_firefox_profile_has_no_chromium_hints():
    h = headers_for(DEFAULT_USER_AGENTS[2])
    assert "sec-ch-ua" not in h and "Sec-Fetch-Mode" in h


def test_unknown_user_agent_gets_minimal_headers():
    h = headers_for("MyCrawler/1.0")
    assert "sec-ch-ua" not in h and h["User-Agent"] == "MyCrawler/1.0"


@respx.mock
def test_site_headers_override_profile():
    seen = {}

    def handler(request):
        seen.update(request.headers)
        return httpx.Response(200, text="ok")

    respx.get(URL).mock(side_effect=handler)
    make(site_extra={"headers": {"Accept-Language": "de-DE"}})[0].fetch(URL)
    assert seen["accept-language"] == "de-DE"


def test_proxy_is_used_from_the_first_request_and_site_overrides_global(monkeypatch):
    used = []
    monkeypatch.setattr(
        HttpFetcher, "_make_client", lambda self, proxy: used.append(proxy) or httpx.Client()
    )
    settings = Settings(proxies=["http://global:1"])
    make(settings=settings)
    make(settings=settings, site_extra={"proxies": ["http://site:2"]})
    assert used == ["http://global:1", "http://site:2"]


@respx.mock
def test_proxy_rotates_after_a_block(monkeypatch):
    used = []
    monkeypatch.setattr(
        HttpFetcher, "_make_client", lambda self, proxy: used.append(proxy) or httpx.Client()
    )
    respx.get(URL).mock(side_effect=[httpx.Response(429), httpx.Response(200, text="ok")])
    fetcher, _ = make(settings=Settings(proxies=["http://p1:1", "http://p2:2"]))
    fetcher.fetch(URL)
    assert used == ["http://p1:1", "http://p2:2"]
