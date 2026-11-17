"""End-to-end: simulator shop -> fetch -> crawl -> store -> detect -> alert."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from pricewatch.config import Settings
from pricewatch.fetchers import HttpFetcher
from pricewatch.models import ChangeEvent, PricePoint, Product, Run
from pricewatch.runner import run_all, run_site
from pricewatch.simulator import create_app

SITE = {
    "name": "mockshop",
    "start_urls": ["http://shop.test/shop"],
    "delay_seconds": 0,
    "selectors": {
        "item": ".product",
        "name": "a.title",
        "price": ".price",
        "url": "a.title::attr(href)",
        "sku": ".sku",
        "availability": ".stock",
    },
    "pagination": {"next_selector": "a[rel=next]::attr(href)", "max_pages": 10},
}


@pytest.fixture
def shop():
    app = create_app(n_products=40, seed=1)
    return app, TestClient(app, base_url="http://shop.test")


@pytest.fixture
def factory(shop):
    _, client = shop
    return lambda site, settings: HttpFetcher(site, settings, client=client)


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_full_cycle_detects_simulated_changes(session_factory, shop, factory, capsys):
    app, client = shop
    settings = Settings.model_validate({"sites": [SITE]})
    site = settings.sites[0]

    first = run_site(site, settings, session_factory, factory)
    assert first.status == "ok"
    assert (first.items, first.pages, first.changes) == (40, 4, 40)  # all "new"
    assert first.alerts_sent == 0  # new listings aren't alertable by default

    log = client.post("/admin/tick", params={"drops": 3, "increases": 2, "stock_flips": 1}).json()
    assert len(log["drops"]) == 3

    second = run_site(site, settings, session_factory, factory)
    assert second.status == "ok" and second.changes == 6
    # 3 drops + 2 increases are alertable; "out_of_stock" is not in the default notify_on.
    assert second.alerts_sent == 5

    assert "ALERT" in capsys.readouterr().out
    with session_factory() as s:
        assert count(s, Product) == 40  # no duplicates after a re-scrape
        assert count(s, PricePoint) == 46
        kinds = sorted(s.scalars(select(ChangeEvent.kind).where(ChangeEvent.kind != "new")))
        assert kinds.count("drop") == 3 and kinds.count("increase") == 2
        price_moves = select(ChangeEvent).where(ChangeEvent.kind.in_(["drop", "increase"]))
        assert all(e.notified for e in s.scalars(price_moves))
        assert count(s, Run) == 2


def test_unchanged_shop_produces_no_events(session_factory, factory):
    settings = Settings.model_validate({"sites": [SITE]})
    site = settings.sites[0]
    run_site(site, settings, session_factory, factory)
    again = run_site(site, settings, session_factory, factory)
    assert again.changes == 0 and again.alerts_sent == 0


def test_failed_site_is_recorded_and_does_not_crash(session_factory):
    class Boom:
        def fetch(self, url):
            raise RuntimeError("never called")

        def close(self): ...

    def broken_factory(site, settings):
        raise RuntimeError("browser failed to launch")

    settings = Settings.model_validate({"sites": [SITE]})
    summary = run_site(settings.sites[0], settings, session_factory, broken_factory)
    assert summary.status == "failed" and "browser failed" in summary.errors[0]
    with session_factory() as s:
        assert s.scalars(select(Run)).one().status == "failed"


def test_run_all_isolates_sites_and_filters(session_factory, factory):
    other = {**SITE, "name": "other"}
    settings = Settings.model_validate({"sites": [SITE, other]})
    results = run_all(settings, session_factory, factory)
    assert {r.site for r in results} == {"mockshop", "other"}
    only = run_all(settings, session_factory, factory, only={"other"})
    assert [r.site for r in only] == ["other"]
