import httpx
import pytest
import respx

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers import BlockedByRobots, FetchError, HttpFetcher

URL = "https://shop.test/items"


def make(respect_robots=False, **kw):
    site = SiteConfig.model_validate(
        {
            "name": "shop",
            "start_urls": [URL],
            "selectors": {"item": ".p", "name": ".n", "price": ".c"},
            "delay_seconds": 0,
            "respect_robots": respect_robots,
        }
    )
    sleeps: list[float] = []
    fetcher = HttpFetcher(site, Settings(), sleep=sleeps.append, **kw)
    return fetcher, sleeps


@respx.mock
def test_fetch_ok():
    respx.get(URL).respond(200, text="<html>hi</html>")
    fetcher, _ = make()
    res = fetcher.fetch(URL)
    assert res.status == 200 and res.text == "<html>hi</html>"


@respx.mock
def test_retries_on_503_then_succeeds():
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, text="ok")]
    )
    fetcher, sleeps = make()
    assert fetcher.fetch(URL).text == "ok"
    assert route.call_count == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]  # exponential backoff


@respx.mock
def test_honours_retry_after_header():
    respx.get(URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "30"}), httpx.Response(200)]
    )
    fetcher, sleeps = make()
    fetcher.fetch(URL)
    assert sleeps == [30.0]


@respx.mock
def test_gives_up_after_max_retries():
    route = respx.get(URL).respond(500)
    fetcher, _ = make(max_retries=2)
    with pytest.raises(FetchError, match="giving up"):
        fetcher.fetch(URL)
    assert route.call_count == 3


@respx.mock
def test_4xx_is_not_retried():
    route = respx.get(URL).respond(404)
    fetcher, _ = make()
    with pytest.raises(FetchError, match="404"):
        fetcher.fetch(URL)
    assert route.call_count == 1


@respx.mock
def test_retries_transport_errors():
    respx.get(URL).mock(side_effect=[httpx.ConnectTimeout("slow"), httpx.Response(200, text="ok")])
    fetcher, _ = make()
    assert fetcher.fetch(URL).text == "ok"


@respx.mock
def test_user_agent_rotates_after_failure():
    seen = []

    def handler(request):
        seen.append(request.headers["user-agent"])
        return httpx.Response(503 if len(seen) == 1 else 200)

    respx.get(URL).mock(side_effect=handler)
    fetcher, _ = make()
    fetcher.fetch(URL)
    assert seen[0] != seen[1]


@respx.mock
def test_robots_disallow_blocks_fetch():
    respx.get("https://shop.test/robots.txt").respond(200, text="User-agent: *\nDisallow: /items")
    page = respx.get(URL).respond(200)
    fetcher, _ = make(respect_robots=True)
    with pytest.raises(BlockedByRobots):
        fetcher.fetch(URL)
    assert not page.called


@respx.mock
def test_missing_robots_allows_fetch():
    respx.get("https://shop.test/robots.txt").respond(404)
    respx.get(URL).respond(200, text="ok")
    fetcher, _ = make(respect_robots=True)
    assert fetcher.fetch(URL).text == "ok"
