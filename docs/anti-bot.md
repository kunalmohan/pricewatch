# Handling bot protection

Many retail sites sit behind Cloudflare, Akamai, Imperva, PerimeterX or DataDome.
pricewatch deals with this in layers, escalating only as far as a site demands,
because every step up is slower and costs more (CPU, proxies, or API credits).

## The ladder

| Tier | `fetcher:` | What it adds | Cost |
|------|-----------|--------------|------|
| 1 | `http` | Coherent browser headers, retries, rate limiting, proxy rotation | lowest |
| 2 | `impersonate` | A real Chrome TLS/HTTP2 fingerprint via `curl_cffi` | low |
| 3 | `browser` | Headless Chromium: runs JS, clears self-resolving challenges, keeps cookies | medium |
| 4 | `api` | A managed unblocker (ScrapingBee, ZenRows, ...) via URL template | per request |
| - | `auto` | Starts at tier 1 and escalates on a block, remembering what worked | adaptive |

Set it per site:

```yaml
sites:
  - name: protected-shop
    fetcher: auto            # or pin one tier: http | impersonate | browser | api
    proxies: ["${SHOP_PROXY}"]
    unblocker:               # optional last resort for `auto`, required for `api`
      url_template: "https://app.scrapingbee.com/api/v1/?api_key=${SCRAPINGBEE_KEY}&url={url}"
```

Optional dependencies are only needed for the tiers you use:

```bash
pip install 'pricewatch[stealth]'                      # tier 2
pip install 'pricewatch[browser]' && playwright install chromium   # tier 3
```

In `auto` mode a tier whose dependency is missing is skipped with a log line.

## Detection comes first

Evasion is pointless if the scraper cannot tell it was blocked. Storing a
"Just a moment..." page as if it were a catalogue silently corrupts your data.
`pricewatch.fetchers.blocks.detect_block` recognises:

- vendor signatures (Cloudflare, Akamai, Imperva, PerimeterX, DataDome)
- `403` / `429` responses
- challenge pages served with **HTTP 200**
- short pages with CAPTCHA wording (large pages that merely *mention* "captcha" are not flagged)

A detected block triggers the response below. If retries do not clear it, a
`BlockedError` (distinct from an ordinary fetch error) is raised, and `auto`
mode uses that signal, and only that signal, to escalate.

## What happens on a block

1. **Rotate identity**: next User-Agent *profile* (headers move together, so a Chrome UA
   always carries matching `sec-ch-ua` hints; a Firefox UA never does) and next proxy.
2. **Back off** exponentially with jitter, honouring `Retry-After` (capped at 2 minutes).
3. **Slow down**: the gap between requests doubles (up to 8x), even if `delay_seconds` is 0,
   and relaxes again after successes.
4. **Give up cleanly**: the run is recorded as `failed`/`partial` with the reason, instead of
   hammering the site.

## Browser tier details

- Hides `navigator.webdriver` and the other common automation tells
- Realistic context: user agent, viewport, locale, timezone, light scrolling and mouse movement
- Waits (up to `challenge_timeout_seconds`) for interstitials that resolve themselves
- Persists cookies to `browser_state_dir`, so a cleared challenge is reused on the next run
  instead of being re-triggered every time

## Boundaries

These are deliberate design choices, not gaps:

- **No CAPTCHA solving.** If a CAPTCHA remains after the tiers above, the run fails with a
  clear `blocked` error. Use a managed unblocker (tier 4) or get access another way.
- **`robots.txt` is respected by default** (`respect_robots: true`), and `auto` never escalates
  past a robots disallow.
- **Be a good citizen**: keep delays realistic, scrape only data you are permitted to, and
  check each site's terms. This tool is intended for price monitoring of public product pages,
  not for bypassing access controls on private or authenticated content.

## Trying it locally

The built-in mock shop can simulate protection, so you can watch the ladder work without
touching a third-party site:

```bash
pricewatch simulate --protection js_challenge   # 503 "checking your browser" interstitial
pricewatch simulate --protection block_all      # permanent 403 wall
```

Point a site with `fetcher: auto` at `http://127.0.0.1:8001/shop`: plain HTTP is stopped,
the impersonating client is stopped (it cannot run JS), and the browser tier clears the
challenge and scrapes the catalogue. The integration tests in
`tests/test_browser_fetcher.py` do exactly this against real Chromium.
