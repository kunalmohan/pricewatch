"""Walk a site's listing pages and collect products."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from pricewatch.config import SiteConfig
from pricewatch.extract import ScrapedItem, extract_items, find_next_page
from pricewatch.fetchers import BlockedByRobots, Fetcher, FetchError

log = logging.getLogger(__name__)


@dataclass
class CrawlResult:
    site: str
    items: list[ScrapedItem] = field(default_factory=list)
    pages: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def crawl_site(site: SiteConfig, fetcher: Fetcher) -> CrawlResult:
    """Fetch every start URL, following pagination, and extract products.

    Failures are recorded rather than raised so one bad page or site never
    aborts the whole run; callers inspect ``result.errors``.
    """
    result = CrawlResult(site=site.name)
    seen_ids: set[str] = set()

    for start in site.start_urls:
        url: str | None = start
        visited: set[str] = set()

        for _ in range(site.pagination.max_pages):
            if url is None or url in visited:  # no next link, or a pagination loop
                break
            visited.add(url)

            try:
                page = fetcher.fetch(url)
            except BlockedByRobots as exc:
                result.errors.append(str(exc))
                break
            except FetchError as exc:
                result.errors.append(f"{url}: {exc}")
                break

            result.pages += 1
            found = extract_items(page.text, page.final_url, site)
            if not found:
                # A 200 page with zero products almost always means the markup
                # changed (or we were served a bot-check page). Surface it.
                result.warnings.append(f"no products matched on {page.final_url}")

            for item in found:
                if item.external_id not in seen_ids:
                    seen_ids.add(item.external_id)
                    result.items.append(item)

            url = find_next_page(page.text, page.final_url, site)

    log.info(
        "%s: %d items, %d pages, %d errors",
        site.name, len(result.items), result.pages, len(result.errors),
    )
    return result
