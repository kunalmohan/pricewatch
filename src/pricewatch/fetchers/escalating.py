"""``fetcher: auto``: start cheap, escalate only when blocked.

Tiers, cheapest first:

1. ``http``         plain HTTP with coherent browser headers
2. ``impersonate``  HTTP with a real browser TLS fingerprint (needs ``stealth`` extra)
3. ``browser``      headless Chromium (needs ``browser`` extra)
4. ``api``          managed unblocker (only if the site configures ``unblocker``)

Only a :class:`BlockedError` triggers escalation; a 404 or a robots.txt
disallow is not something a stronger client should override. Once a tier
works, later requests in the run start there instead of re-probing the
cheaper, blocked ones. Tiers whose optional dependency is not installed are
skipped with a log message.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.base import BlockedError, Fetcher, FetchResult
from pricewatch.fetchers.http import HttpFetcher

log = logging.getLogger(__name__)

TierFactory = Callable[[], Fetcher]


def default_tiers(site: SiteConfig, settings: Settings) -> list[tuple[str, TierFactory]]:
    has_unblocker = site.unblocker is not None
    # The cheap tiers probe with fewer retries since a stronger tier is waiting behind them.
    probe_retries = 1

    def http() -> Fetcher:
        return HttpFetcher(site, settings, max_retries=probe_retries)

    def impersonate() -> Fetcher:
        from pricewatch.fetchers.impersonate import ImpersonateFetcher

        return ImpersonateFetcher(site, settings, max_retries=probe_retries)

    def browser() -> Fetcher:
        from pricewatch.fetchers.browser import BrowserFetcher

        return BrowserFetcher(site, settings)

    tiers: list[tuple[str, TierFactory]] = [
        ("http", http),
        ("impersonate", impersonate),
        ("browser", browser),
    ]
    if has_unblocker:

        def api() -> Fetcher:
            from pricewatch.fetchers.api import ApiFetcher

            return ApiFetcher(site, settings)

        tiers.append(("api", api))
    return tiers


class EscalatingFetcher:
    def __init__(
        self,
        site: SiteConfig,
        settings: Settings,
        tiers: list[tuple[str, TierFactory]] | None = None,
    ) -> None:
        self.site = site
        self._tiers = tiers if tiers is not None else default_tiers(site, settings)
        self._built: dict[int, Fetcher] = {}
        self._unavailable: set[int] = set()
        self._start = 0  # lowest tier still worth trying
        self.tier_used: str | None = None

    def fetch(self, url: str) -> FetchResult:
        tried: list[str] = []
        last: BlockedError | None = None

        for index in range(self._start, len(self._tiers)):
            name, _ = self._tiers[index]
            fetcher = self._get(index)
            if fetcher is None:
                continue
            tried.append(name)
            try:
                result = fetcher.fetch(url)
            except BlockedError as exc:
                log.warning("%s: tier '%s' blocked (%s); escalating", self.site.name, name,
                            exc.reason)
                last = exc
                continue
            if index > self._start:
                log.info("%s: escalated to tier '%s'", self.site.name, name)
            self._start = index  # later requests skip tiers already shown to be blocked
            self.tier_used = name
            return result

        reason = last.reason if last else "no_tier_available"
        raise BlockedError(
            f"blocked on {url}; tried tiers: {', '.join(tried) or 'none'}", reason=reason
        )

    def close(self) -> None:
        for fetcher in self._built.values():
            fetcher.close()
        self._built.clear()

    def _get(self, index: int) -> Fetcher | None:
        if index in self._unavailable:
            return None
        if index not in self._built:
            name, factory = self._tiers[index]
            try:
                self._built[index] = factory()
            except ImportError as exc:
                log.warning("%s: tier '%s' unavailable (%s)", self.site.name, name, exc)
                self._unavailable.add(index)
                return None
        return self._built[index]
