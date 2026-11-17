from sqlalchemy import func, select

from pricewatch.crawler import CrawlResult
from pricewatch.extract import ScrapedItem
from pricewatch.models import ChangeEvent, PricePoint, Product
from pricewatch.repository import finish_run, record_observations, start_run


def item(price=1000, in_stock=True, ext="p1", name="Widget"):
    return ScrapedItem(
        external_id=ext, name=name, url=f"https://x.test/{ext}",
        price_cents=price, currency="USD", in_stock=in_stock,
    )


def observe(session, items, site="shop"):
    run = start_run(session, site)
    events = record_observations(session, run, items)
    session.commit()
    return run, events


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_first_sighting_creates_product_history_and_new_event(session):
    _, events = observe(session, [item()])
    assert [e.kind for e in events] == ["new"]
    assert count(session, Product) == 1 and count(session, PricePoint) == 1


def test_unchanged_price_adds_no_history_but_updates_last_seen(session):
    observe(session, [item()])
    first_seen = session.scalar(select(Product.last_seen_at))
    _, events = observe(session, [item()])
    assert events == []
    assert count(session, PricePoint) == 1
    assert session.scalar(select(Product.last_seen_at)) >= first_seen


def test_price_drop_recorded(session):
    observe(session, [item(1000)])
    _, events = observe(session, [item(800)])
    assert [(e.kind, e.old_price_cents, e.new_price_cents, e.pct) for e in events] == [
        ("drop", 1000, 800, -20.0)
    ]
    product = session.scalars(select(Product)).one()
    assert product.current_price_cents == 800
    assert count(session, PricePoint) == 2


def test_hidden_price_keeps_last_known_value_on_stock_change(session):
    observe(session, [item(1000)])
    _, events = observe(session, [item(None, in_stock=False)])
    assert [e.kind for e in events] == ["out_of_stock"]
    product = session.scalars(select(Product)).one()
    assert product.current_price_cents == 1000 and product.in_stock is False
    last = session.scalars(select(PricePoint).order_by(PricePoint.id.desc())).first()
    assert last.price_cents == 1000


def test_sites_are_isolated(session):
    observe(session, [item(1000)], site="a")
    _, events = observe(session, [item(1000)], site="b")
    assert [e.kind for e in events] == ["new"]
    assert count(session, Product) == 2


def test_finish_run_status(session):
    run = start_run(session, "shop")
    ok = CrawlResult(site="shop", items=[item()], pages=2)
    assert finish_run(session, run, ok, 1).status == "ok"
    partial = CrawlResult(site="shop", items=[item()], errors=["boom"])
    assert finish_run(session, run, partial, 0).status == "partial"
    failed = CrawlResult(site="shop", errors=["boom"])
    assert finish_run(session, run, failed, 0).status == "failed"
    assert run.errors == ["boom"]


def test_events_link_back_to_product(session):
    observe(session, [item(1000)])
    observe(session, [item(900)])
    ev = session.scalars(select(ChangeEvent).where(ChangeEvent.kind == "drop")).one()
    assert ev.product.name == "Widget"
