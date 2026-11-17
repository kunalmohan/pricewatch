from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class FetchError(Exception):
    """A page could not be retrieved."""


class BlockedByRobots(FetchError):
    """robots.txt disallows fetching this URL for our user agent."""


@dataclass(frozen=True)
class FetchResult:
    url: str  # URL that was requested
    final_url: str  # URL after redirects (used to resolve relative links)
    status: int
    text: str


class Fetcher(Protocol):
    def fetch(self, url: str) -> FetchResult: ...

    def close(self) -> None: ...
