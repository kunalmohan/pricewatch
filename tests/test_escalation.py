import httpx
import pytest
import respx

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers import (
    BlockedByRobots,
    BlockedError,
    FetchError,
    FetchResult,
    build_fetcher,
)
from pricewatch.fetchers.api import ApiFetcher
from pricewatch.fetchers.escalating import EscalatingFetcher


def site(**extra):
    return SiteConfig.model_validate(
        {
            "name": "shop",
            "start_urls": ["https://shop.test/x"],
            "selectors": {"item": ".p", "name": ".n", "price": ".c"},
            "delay_seconds": 0,
            "respect_robots": False,
            **extra,
        }
    )


class Tier:
    """Scripted stand-in for a fetcher tier."""

    def __init__(self, outcome):
        self.outcome, self.calls, self.closed = outcome, 0, False

    def fetch(self, url):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return FetchResult(url=url, final_url=url, status=200, text=self.outcome)

    def close(self):
        self.closed = True


def blocked(reason="cloudflare_challenge"):
    return BlockedError("blocked", reason=reason)


def build(*tiers):
    return EscalatingFetcher(
        site(), Settings(), tiers=[(n, (lambda t=t: t)) for n, t in tiers]
    )


def test_uses_cheapest_tier_when_it_works():
    http, browser = Tier("ok"), Tier("ok")
    f = build(("http", http), ("browser", browser))
    assert f.fetch("u").text == "ok"
    assert (http.calls, browser.calls, f.tier_used) == (1, 0, "http")


def test_escalates_on_block_and_remembers_the_working_tier():
    http, imp, browser = Tier(blocked()), Tier(blocked()), Tier("rendered")
    f = build(("http", http), ("impersonate", imp), ("browser", browser))
    assert f.fetch("u1").text == "rendered"
    assert f.tier_used == "browser"
    f.fetch("u2")
    # second request starts at the browser tier; blocked tiers are not re-probed
    assert (http.calls, imp.calls, browser.calls) == (1, 1, 2)


def test_raises_blocked_error_listing_tiers_when_all_blocked():
    f = build(("http", Tier(blocked("http_403"))), ("browser", Tier(blocked("perimeterx"))))
    with pytest.raises(BlockedError) as exc:
        f.fetch("u")
    assert "http, browser" in str(exc.value) and exc.value.reason == "perimeterx"


def test_non_block_errors_do_not_escalate():
    http, browser = Tier(FetchError("HTTP 404")), Tier("ok")
    f = build(("http", http), ("browser", browser))
    with pytest.raises(FetchError, match="404"):
        f.fetch("u")
    assert browser.calls == 0


def test_robots_disallow_does_not_escalate():
    browser = Tier("ok")
    f = build(("http", Tier(BlockedByRobots("no"))), ("browser", browser))
    with pytest.raises(BlockedByRobots):
        f.fetch("u")
    assert browser.calls == 0


def test_skips_tiers_with_missing_optional_dependency():
    def missing():
        raise ImportError("curl_cffi not installed")

    browser = Tier("ok")
    f = EscalatingFetcher(
        site(),
        Settings(),
        tiers=[("http", lambda: Tier(blocked())), ("impersonate", missing),
               ("browser", lambda: browser)],
    )
    assert f.fetch("u").text == "ok"


def test_close_closes_only_tiers_that_were_built():
    http, browser = Tier("ok"), Tier("ok")
    f = build(("http", http), ("browser", browser))
    f.fetch("u")
    f.close()
    assert http.closed and not browser.closed


def test_default_tiers_include_api_only_when_configured():
    plain = EscalatingFetcher(site(fetcher="auto"), Settings())
    assert [n for n, _ in plain._tiers] == ["http", "impersonate", "browser"]
    unblocker = {"url_template": "https://api.test/?url={url}"}
    with_api = EscalatingFetcher(site(fetcher="auto", unblocker=unblocker), Settings())
    assert [n for n, _ in with_api._tiers][-1] == "api"


def test_factory_builds_auto():
    f = build_fetcher(site(fetcher="auto"), Settings())
    assert isinstance(f, EscalatingFetcher)


@respx.mock
def test_api_fetcher_wraps_url_and_keeps_real_final_url(monkeypatch):
    route = respx.get("https://api.test/v1").mock(
        return_value=httpx.Response(200, text="<p>real page</p>")
    )
    cfg = site(
        fetcher="api",
        unblocker={"url_template": "https://api.test/v1?key=K&url={url}", "headers": {"X": "1"}},
    )
    fetcher = ApiFetcher(cfg, Settings(), sleep=lambda _: None)
    result = fetcher.fetch("https://shop.test/a b?x=1&y=2")
    req = route.calls[0].request
    assert req.url.params["url"] == "https://shop.test/a b?x=1&y=2"
    assert req.url.params["key"] == "K" and req.headers["x"] == "1"
    assert result.final_url == "https://shop.test/a b?x=1&y=2" and result.text == "<p>real page</p>"
    fetcher.close()


@respx.mock
def test_api_fetcher_robots_check_bypasses_the_api():
    respx.get("https://shop.test/robots.txt").respond(200, text="User-agent: *\nDisallow: /x")
    api = respx.get("https://api.test/v1").respond(200, text="nope")
    cfg = site(
        fetcher="api",
        respect_robots=True,
        unblocker={"url_template": "https://api.test/v1?url={url}"},
    )
    fetcher = ApiFetcher(cfg, Settings(), sleep=lambda _: None)
    with pytest.raises(BlockedByRobots):
        fetcher.fetch("https://shop.test/x")
    assert not api.called
    fetcher.close()
