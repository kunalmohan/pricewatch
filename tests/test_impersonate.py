import pytest

pytest.importorskip("curl_cffi")

from pricewatch.config import Settings, SiteConfig  # noqa: E402
from pricewatch.fetchers import BlockedError, build_fetcher  # noqa: E402
from pricewatch.fetchers.impersonate import ImpersonateFetcher  # noqa: E402


class FakeResponse:
    def __init__(self, status=200, text="ok", headers=None, url="https://shop.test/x"):
        self.status_code, self.text, self.headers, self.url = status, text, headers or {}, url


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, headers=None):
        self.calls.append((url, headers))
        return self.responses.pop(0)

    def close(self): ...


def make(responses, **site_extra):
    site = SiteConfig.model_validate(
        {
            "name": "shop",
            "fetcher": "impersonate",
            "start_urls": ["https://shop.test/x"],
            "selectors": {"item": ".p", "name": ".n", "price": ".c"},
            "delay_seconds": 0,
            "respect_robots": False,
            **site_extra,
        }
    )
    session = FakeSession(responses)
    return ImpersonateFetcher(site, Settings(), client=session, sleep=lambda _: None), session


def test_factory_builds_impersonate_fetcher():
    site = SiteConfig.model_validate(
        {
            "name": "s",
            "fetcher": "impersonate",
            "start_urls": ["https://x.test/"],
            "selectors": {"item": ".p", "name": ".n", "price": ".c"},
        }
    )
    fetcher = build_fetcher(site, Settings())
    assert isinstance(fetcher, ImpersonateFetcher)
    fetcher.close()


def test_does_not_override_browser_headers():
    fetcher, session = make([FakeResponse()])
    fetcher.fetch("https://shop.test/x")
    assert session.calls == [("https://shop.test/x", {})]


def test_explicit_site_headers_are_layered_on():
    fetcher, session = make([FakeResponse()], headers={"Accept-Language": "fr"})
    fetcher.fetch("https://shop.test/x")
    assert session.calls[0][1] == {"Accept-Language": "fr"}


def test_block_handling_is_inherited():
    fetcher, _ = make([FakeResponse(403, "<title>Just a moment...</title>")] * 4)
    with pytest.raises(BlockedError):
        fetcher.fetch("https://shop.test/x")


def test_retries_then_succeeds():
    fetcher, session = make([FakeResponse(429), FakeResponse(200, "fine")])
    assert fetcher.fetch("https://shop.test/x").text == "fine"
    assert len(session.calls) == 2
