"""Persistence operations: record a scrape run and the changes it revealed."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from pricewatch.changes import detect_changes
from pricewatch.crawler import CrawlResult
from pricewatch.extract import ScrapedItem
from pricewatch.models import ChangeEvent, PricePoint, Product, Run, utcnow


def start_run(session: Session, site: str) -> Run:
    run = Run(site=site)
    session.add(run)
    session.flush()
    return run


def record_observations(
    session: Session, run: Run, items: Sequence[ScrapedItem]
) -> list[ChangeEvent]:
    """Upsert products, append history where something changed, return new events."""
    existing = {
        p.external_id: p
        for p in session.scalars(select(Product).where(Product.site == run.site))
    }
    now = utcnow()
    events: list[ChangeEvent] = []

    for item in items:
        product = existing.get(item.external_id)

        if product is None:
            product = Product(
                site=run.site,
                external_id=item.external_id,
                name=item.name,
                url=item.url,
                image_url=item.image_url,
                currency=item.currency,
                current_price_cents=item.price_cents,
                in_stock=item.in_stock,
                first_seen_at=now,
                last_seen_at=now,
                last_changed_at=now,
            )
            session.add(product)
            session.flush()  # need product.id for history/events
            existing[item.external_id] = product
            changes = detect_changes(
                is_new=True,
                prev_price_cents=None,
                prev_in_stock=None,
                new_price_cents=item.price_cents,
                new_in_stock=item.in_stock,
            )
            session.add(
                PricePoint(
                    product_id=product.id,
                    price_cents=item.price_cents,
                    currency=item.currency,
                    in_stock=item.in_stock,
                    observed_at=now,
                    run_id=run.id,
                )
            )
        else:
            changes = detect_changes(
                is_new=False,
                prev_price_cents=product.current_price_cents,
                prev_in_stock=product.in_stock,
                new_price_cents=item.price_cents,
                new_in_stock=item.in_stock,
            )
            product.last_seen_at = now
            product.name = item.name
            product.url = item.url or product.url
            product.image_url = item.image_url or product.image_url
            if changes:
                # Keep the last known value when a field is hidden (e.g. price on sold-out items).
                new_price = item.price_cents if item.price_cents is not None else (
                    product.current_price_cents
                )
                new_stock = item.in_stock if item.in_stock is not None else product.in_stock
                product.current_price_cents = new_price
                product.in_stock = new_stock
                product.currency = item.currency or product.currency
                product.last_changed_at = now
                session.add(
                    PricePoint(
                        product_id=product.id,
                        price_cents=new_price,
                        currency=product.currency,
                        in_stock=new_stock,
                        observed_at=now,
                        run_id=run.id,
                    )
                )
            elif product.current_price_cents is None and item.price_cents is not None:
                # First time we managed to read a price; not an alertable change.
                product.current_price_cents = item.price_cents

        for change in changes:
            event = ChangeEvent(
                product_id=product.id,
                run_id=run.id,
                kind=change.kind.value,
                old_price_cents=change.old_price_cents,
                new_price_cents=change.new_price_cents,
                pct=change.pct,
                created_at=now,
            )
            event.product = product
            session.add(event)
            events.append(event)

    session.flush()
    return events


def finish_run(session: Session, run: Run, crawl: CrawlResult, changes: int) -> Run:
    run.finished_at = utcnow()
    run.pages = crawl.pages
    run.items_found = len(crawl.items)
    run.changes = changes
    run.errors = list(crawl.errors)
    run.warnings = list(crawl.warnings)
    if crawl.errors and not crawl.items:
        run.status = "failed"
    elif crawl.errors:
        run.status = "partial"
    else:
        run.status = "ok"
    session.flush()
    return run
