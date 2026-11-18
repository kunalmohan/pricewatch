"""Browser-like request header profiles.

Bot detectors cross-check headers: a Chrome User-Agent with no ``sec-ch-ua``
hints, or a Firefox UA that sends them, is an instant tell. Each profile here is
internally consistent, and we rotate whole profiles rather than just the UA string.
"""

from __future__ import annotations

from dataclasses import dataclass

_CHROME = "124"
_UA_CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    f"(KHTML, like Gecko) Chrome/{_CHROME}.0.0.0 Safari/537.36"
)
_UA_CHROME_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    f"(KHTML, like Gecko) Chrome/{_CHROME}.0.0.0 Safari/537.36"
)
_UA_FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"

DEFAULT_USER_AGENTS = [_UA_CHROME_MAC, _UA_CHROME_WIN, _UA_FIREFOX_LINUX]


@dataclass(frozen=True)
class Profile:
    user_agent: str
    headers: dict[str, str]


def headers_for(user_agent: str, accept_language: str = "en-US,en;q=0.9") -> dict[str, str]:
    """Build a coherent header set for a User-Agent string.

    Unknown UAs get a minimal, generic set rather than mismatched browser hints.
    """
    base = {
        "User-Agent": user_agent,
        "Accept-Language": accept_language,
        "Accept-Encoding": "gzip, deflate",
        "Upgrade-Insecure-Requests": "1",
    }
    if "Firefox/" in user_agent:
        return {
            **base,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
        }
    if "Chrome/" in user_agent:
        major = user_agent.split("Chrome/")[1].split(".")[0]
        if "Windows" in user_agent:
            platform = '"Windows"'
        elif "Macintosh" in user_agent:
            platform = '"macOS"'
        else:
            platform = '"Linux"'
        return {
            **base,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
                "image/webp,image/apng,*/*;q=0.8"
            ),
            "sec-ch-ua": (
                f'"Chromium";v="{major}", "Google Chrome";v="{major}", "Not-A.Brand";v="99"'
            ),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": platform,
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
        }
    return {**base, "Accept": "text/html,application/xhtml+xml"}
