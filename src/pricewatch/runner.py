"""Orchestrate scrape cycles: crawl -> store -> detect changes -> alert."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from pricewatch.alerts import dispatch_alerts
from pricewatch.config import Settings, SiteConfig
from pricewatch.crawler import CrawlResult, crawl_site
from pricewatch.db import session_scope
from pricewatch.fetchers import Fetcher, build_fetcher
from pricewatch.repository import finish_run, record_observations, start_run

log = logging.getLogger(__name__)

FetcherFactory = Callable[[SiteConfig, Settings], Fetcher]


@dataclass(frozen=True)
class RunSummary:
    site: str
    status: str
    items: int
    pages: int
    changes: int
    alerts_sent: int
    errors: list[str]
    warnings: list[str]


def run_site(
    site: SiteConfig,
    settings: Settings,
    session_factory: sessionmaker[Session],
    fetcher_factory: FetcherFactory | None = None,
) -> RunSummary:
    """Scrape one site and persist the outcome. Never raises for scrape failures."""
    fetcher_factory = fetcher_factory or build_fetcher  # resolved late so it can be patched
    with session_scope(session_factory) as session:
        run = start_run(session, site.name)

    fetcher: Fetcher | None = None
    try:
        fetcher = fetcher_factory(site, settings)
        crawl = crawl_site(site, fetcher)
    except Exception as exc:  # e.g. browser failed to launch; keep the other sites going
        log.exception("%s: crawl crashed", site.name)
        crawl = CrawlResult(site=site.name, errors=[f"{type(exc).__name__}: {exc}"])
    finally:
        if fetcher is not None:
            fetcher.close()

    with session_scope(session_factory) as session:
        run = session.merge(run)
        events = record_observations(session, run, crawl.items) if crawl.items else []
        finish_run(session, run, crawl, changes=len(events))
        # Alert inside the transaction so `notified` flags commit with the data.
        sent = dispatch_alerts(events, settings.alerts)
        summary = RunSummary(
            site=site.name,
            status=run.status,
            items=len(crawl.items),
            pages=crawl.pages,
            changes=len(events),
            alerts_sent=sent,
            errors=list(crawl.errors),
            warnings=list(crawl.warnings),
        )
    return summary


def run_all(
    settings: Settings,
    session_factory: sessionmaker[Session],
    fetcher_factory: FetcherFactory | None = None,
    max_workers: int = 4,
    only: set[str] | None = None,
) -> list[RunSummary]:
    """Scrape every enabled site (optionally a subset) concurrently."""
    sites = [s for s in settings.enabled_sites() if only is None or s.name in only]
    if not sites:
        return []
    with ThreadPoolExecutor(max_workers=min(max_workers, len(sites))) as pool:
        futures = [
            pool.submit(run_site, s, settings, session_factory, fetcher_factory) for s in sites
        ]
        return [f.result() for f in futures]
