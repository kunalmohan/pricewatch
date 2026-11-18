from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.base import (
    BlockedByRobots,
    BlockedError,
    Fetcher,
    FetchError,
    FetchResult,
)
from pricewatch.fetchers.http import HttpFetcher


def build_fetcher(site: SiteConfig, settings: Settings) -> Fetcher:
    """Create the fetcher a site asks for."""
    if site.fetcher == "auto":
        from pricewatch.fetchers.escalating import EscalatingFetcher

        return EscalatingFetcher(site, settings)
    if site.fetcher == "api":
        from pricewatch.fetchers.api import ApiFetcher

        return ApiFetcher(site, settings)
    if site.fetcher == "impersonate":
        from pricewatch.fetchers.impersonate import ImpersonateFetcher  # optional dependency

        return ImpersonateFetcher(site, settings)
    if site.fetcher == "browser":
        from pricewatch.fetchers.browser import BrowserFetcher  # optional dependency

        return BrowserFetcher(site, settings)
    return HttpFetcher(site, settings)


__all__ = [
    "BlockedByRobots",
    "BlockedError",
    "FetchError",
    "FetchResult",
    "Fetcher",
    "HttpFetcher",
    "build_fetcher",
]
