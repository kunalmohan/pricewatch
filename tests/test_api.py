import pytest
from fastapi.testclient import TestClient

from pricewatch.api.app import create_app
from pricewatch.crawler import CrawlResult
from pricewatch.extract import ScrapedItem
from pricewatch.repository import finish_run, record_observations, start_run


def item(ext, price, in_stock=True, name=None):
    return ScrapedItem(
        external_id=ext, name=name or f"Product {ext}", url=f"https://x.test/{ext}",
        price_cents=price, currency="USD", in_stock=in_stock,
    )


def scrape(session, site, items, errors=()):
    run = start_run(session, site)
    events = record_observations(session, run, items)
    finish_run(session, run, CrawlResult(site=site, items=list(items), pages=1,
                                         errors=list(errors)), len(events))
    session.commit()


@pytest.fixture
def client(session_factory):
    with session_factory() as s:
        scrape(s, "alpha", [item("a1", 10000, name="Blue Kettle"), item("a2", 5000)])
        scrape(s, "alpha", [item("a1", 8000, name="Blue Kettle"), item("a2", 5000)])  # drop
        scrape(s, "alpha", [item("a1", 9000, name="Blue Kettle"),
                            item("a2", 5000, in_stock=False)])                         # inc + oos
        scrape(s, "beta", [item("b1", 700)])
        scrape(s, "gamma", [], errors=["blocked"])
    return TestClient(create_app(session_factory))


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_dashboard_served(client):
    res = client.get("/")
    assert res.status_code == 200 and "pricewatch" in res.text and "<script>" in res.text


def test_stats_counts_and_site_health(client):
    stats = client.get("/api/stats", params={"hours": 24}).json()
    assert stats["products"] == 3
    assert stats["changes"]["drop"] == 1 and stats["changes"]["increase"] == 1
    sites = {s["site"]: s for s in stats["sites"]}
    assert sites["alpha"]["last_status"] == "ok" and sites["alpha"]["products"] == 2
    assert sites["gamma"]["last_status"] == "failed" and sites["gamma"]["products"] == 0


def test_stats_site_filter(client):
    stats = client.get("/api/stats", params={"site": "beta"}).json()
    assert stats["products"] == 1 and stats["changes"] == {"new": 1}


def test_products_filtering_search_and_sort(client):
    names = lambda params: [p["name"] for p in client.get("/api/products", params=params).json()]  # noqa: E731
    assert len(names({})) == 3
    assert names({"site": "beta"}) == ["Product b1"]
    assert names({"q": "kettle"}) == ["Blue Kettle"]
    assert names({"sort": "price_desc"})[0] == "Blue Kettle"
    assert names({"in_stock": "false"}) == ["Product a2"]


def test_products_returns_decimal_prices(client):
    kettle = client.get("/api/products", params={"q": "kettle"}).json()[0]
    assert kettle["price"] == 90.0 and kettle["currency"] == "USD"


def test_pagination_limits(client):
    assert len(client.get("/api/products", params={"limit": 1}).json()) == 1
    assert client.get("/api/products", params={"limit": 0}).status_code == 422


def test_history_summary_and_points(client):
    pid = client.get("/api/products", params={"q": "kettle"}).json()[0]["id"]
    hist = client.get(f"/api/products/{pid}/history").json()
    assert [p["price"] for p in hist["points"]] == [100.0, 80.0, 90.0]
    sm = hist["summary"]
    assert (sm["current"], sm["lowest"], sm["highest"], sm["first"]) == (90.0, 80.0, 100.0, 100.0)
    assert sm["change_since_first_pct"] == -10.0


def test_history_404(client):
    assert client.get("/api/products/9999/history").status_code == 404


def test_changes_feed_filters(client):
    all_ = client.get("/api/changes").json()
    assert {c["kind"] for c in all_} >= {"new", "drop", "increase", "out_of_stock"}
    drops = client.get("/api/changes", params={"kind": "drop"}).json()
    assert len(drops) == 1 and drops[0]["old_price"] == 100.0 and drops[0]["new_price"] == 80.0
    beta = client.get("/api/changes", params={"site": "beta"}).json()
    assert beta and all(c["site"] == "beta" for c in beta)
    assert client.get("/api/changes", params={"hours": 1}).status_code == 200


def test_runs_listing_includes_failures(client):
    runs = client.get("/api/runs").json()
    failed = [r for r in runs if r["status"] == "failed"]
    assert failed and failed[0]["errors"] == ["blocked"]
    assert all(r["site"] == "beta" for r in client.get("/api/runs", params={"site": "beta"}).json())
