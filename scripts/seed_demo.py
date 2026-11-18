"""Build a demo database by running the real pipeline against simulated shops.

Everything here is SIMULATED data: two mock shops whose prices drift on a
simulated clock (one cycle every 6 hours for 21 days), plus a third shop that is
behind a permanent bot wall so the dashboard has a failing site to show. The
fetch -> crawl -> store -> detect-changes code is the production code path; only
the websites and the clock are fake.

    python scripts/seed_demo.py            # writes data/demo.db
    pricewatch serve -c config/demo.yaml
"""

from __future__ import annotations

import logging
import sys
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text, update

import pricewatch.repository as repository
from pricewatch.config import Settings
from pricewatch.db import init_db, make_engine, make_session_factory, session_scope
from pricewatch.fetchers import HttpFetcher
from pricewatch.models import Run, utcnow
from pricewatch.runner import run_site
from pricewatch.simulator import create_app

DB = Path("data/demo.db")
DAYS, CYCLE_HOURS = 21, 6

SELECTORS = {
    "item": ".product", "name": "a.title", "price": ".price", "url": "a.title::attr(href)",
    "sku": ".sku", "availability": ".stock",
}


def site(name: str, host: str) -> dict:
    return {
        "name": name, "currency": "USD", "delay_seconds": 0, "respect_robots": False,
        "start_urls": [f"http://{host}/shop"], "selectors": SELECTORS,
        "pagination": {"next_selector": "a[rel=next]::attr(href)", "max_pages": 10},
    }


def main() -> None:
    logging.disable(logging.WARNING)  # the bot-wall site would otherwise log every cycle
    if DB.exists():
        DB.unlink()
    settings = Settings.model_validate({
        "database_url": f"sqlite:///{DB}",
        # No channel fires during seeding: nothing is alertable.
        "alerts": {"rules": {"notify_on": []}},
        "sites": [site("northwind-outlet", "northwind.test"),
                  site("acme-direct", "acme.test"),
                  site("globex-protected", "globex.test")],
    })
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)

    shops = {
        "northwind-outlet": TestClient(create_app(40, seed=11), base_url="http://northwind.test"),
        "acme-direct": TestClient(create_app(32, seed=23), base_url="http://acme.test"),
        "globex-protected": TestClient(create_app(20, seed=5, protection="block_all"),
                                       base_url="http://globex.test"),
    }

    def fetcher_factory(cfg, st):
        return HttpFetcher(cfg, st, client=shops[cfg.name], sleep=lambda _: None, max_retries=1)

    start = utcnow() - timedelta(days=DAYS)
    clock = {"now": start}
    repository.utcnow = lambda: clock["now"]          # simulated clock for stored timestamps

    cycles = DAYS * 24 // CYCLE_HOURS
    for i in range(cycles):
        clock["now"] = start + timedelta(hours=i * CYCLE_HOURS)
        for cfg in settings.sites:
            run_site(cfg, settings, factory, fetcher_factory)
            with session_scope(factory) as session:   # Run.started_at defaults to the real clock
                last = session.query(Run).filter_by(site=cfg.name).order_by(Run.id.desc()).first()
                session.execute(update(Run).where(Run.id == last.id)
                                .values(started_at=clock["now"]))
        for name in ("northwind-outlet", "acme-direct"):
            shops[name].post("/admin/tick", params={"drops": 1, "increases": 1, "stock_flips": 1})

    # leave the final cycle looking recent, as if the last scrape just finished
    shift = utcnow() - clock["now"]
    timestamp_columns = {
        "runs": ("started_at", "finished_at"),
        "products": ("first_seen_at", "last_seen_at", "last_changed_at"),
        "price_points": ("observed_at",),
        "change_events": ("created_at",),
    }
    with session_scope(factory) as session:
        for table, cols in timestamp_columns.items():
            for col in cols:
                session.execute(text(
                    f"UPDATE {table} SET {col} = datetime({col}, :s) WHERE {col} IS NOT NULL"
                ), {"s": f"+{int(shift.total_seconds())} seconds"})
    print(f"Seeded {DB} with {cycles} simulated cycles over {DAYS} days.", file=sys.stderr)


if __name__ == "__main__":
    main()
