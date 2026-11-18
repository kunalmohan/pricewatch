"""Fetch through a managed unblocking/rendering API (ScrapingBee, ZenRows, etc.).

The last rung of the ladder: slower and paid per request, but it handles sites
that defeat everything local. Provider-agnostic: you supply a URL template.

.. code-block:: yaml

    fetcher: api
    unblocker:
      url_template: "https://app.scrapingbee.com/api/v1/?api_key=${SCRAPINGBEE_KEY}&url={url}"

``{url}`` is replaced with the URL-encoded target.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.base import FetchResult
from pricewatch.fetchers.http import HttpFetcher


class ApiFetcher(HttpFetcher):
    def __init__(self, site: SiteConfig, settings: Settings, **kwargs: Any) -> None:
        assert site.unblocker is not None  # guaranteed by config validation
        self._unblocker = site.unblocker
        super().__init__(site, settings, **kwargs)
        # robots.txt is for crawlers and should not burn API credits.
        self._direct = httpx.Client(timeout=10, follow_redirects=True)

    def _get(self, url: str, headers: dict[str, str]) -> Any:
        if url.endswith("/robots.txt"):
            return self._direct.get(url, headers=headers)
        target = self._unblocker.url_template.replace("{url}", quote(url, safe=""))
        return self._client.get(target, headers=self._unblocker.headers)

    def fetch(self, url: str) -> FetchResult:
        result = super().fetch(url)
        # Relative links on the page resolve against the real site, not the API host.
        return FetchResult(url=url, final_url=url, status=result.status, text=result.text)

    def close(self) -> None:
        super().close()
        self._direct.close()
