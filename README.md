# pricewatch

**Config-driven price and competitor monitoring.** Point it at product listing
pages, describe them with CSS selectors in YAML, and it tracks price and stock
history, detects changes, and alerts you on Slack, email or a webhook. It copes
with bot protection by escalating from plain HTTP to a browser-grade TLS
fingerprint to headless Chromium, and only as far as a site demands.

![Dashboard, light theme](docs/img/dash-light.png)

> The screenshots use **simulated data**: three mock shops on a simulated clock,
> pushed through the real pipeline (`python scripts/seed_demo.py`). One shop sits
> behind a permanent bot wall, which is why it shows as failing.

## Why it exists

Price monitoring is one of the most common scraping jobs, and most scripts fail
in the same ways: they break silently when a layout changes, store a "checking
your browser" page as if it were data, hammer a site until they are banned, or
alert on noise. pricewatch is built around not doing those things.

- **Adding a site is a YAML entry**, not code, and `pricewatch check-site` shows
  exactly what would be extracted before anything is stored.
- **It knows when it has been blocked** (Cloudflare, Akamai, Imperva,
  PerimeterX, DataDome signatures, 403/429, and challenges served as HTTP 200)
  and responds instead of storing garbage.
- **Failures are visible.** Every run is logged; a page that returns 200 with
  zero products raises a "layout probably changed" warning.
- **Alerts are filtered and batched**: minimum percent/absolute change, event
  types, one digest per channel per run.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/kunalmohan/pricewatch.git && cd pricewatch
make install                       # venv + deps (+ Chromium for the browser tier)

# 1. See it working on simulated data, no network needed
make demo                          # seeds 21 days of history, serves http://localhost:8000

# 2. Try it on real public scraping sandboxes
cp config/sites.example.yaml config/sites.yaml
.venv/bin/pricewatch check-site books-toscrape      # dry run: what would be extracted?
.venv/bin/pricewatch run                            # scrape every enabled site once
.venv/bin/pricewatch changes                        # what moved
.venv/bin/pricewatch serve                          # dashboard + API
.venv/bin/pricewatch watch                          # scrape on a schedule
```

The two bundled real sites (`books.toscrape.com`, `webscraper.io` test sites) are
public sandboxes that exist for scraping practice.

## Commands

| Command | Purpose |
|---|---|
| `pricewatch validate` | Check the config and list sites. |
| `pricewatch check-site NAME` | Dry-run one site and print what it extracts. Writes nothing. |
| `pricewatch run [-s SITE]` | Scrape once. |
| `pricewatch watch` | Scrape every `interval_minutes` until stopped. |
| `pricewatch products` / `changes` | Tracked products / recent changes in the terminal. |
| `pricewatch serve` | Dashboard and read-only JSON API (docs at `/docs`). |
| `pricewatch simulate [--protection ...]` | Mock shop whose prices change, optionally behind a bot wall. |

## Configuring a site

```yaml
sites:
  - name: books-toscrape
    currency: GBP
    start_urls: ["https://books.toscrape.com/catalogue/category/books/mystery_3/index.html"]
    selectors:
      item: article.product_pod          # one match per product card
      name: h3 a::attr(title)            # the rest are relative to the card
      price: p.price_color
      url: h3 a::attr(href)
      availability: p.instock.availability
    pagination:
      next_selector: li.next a::attr(href)
      max_pages: 5
```

On a live run this extracts 32 books over 2 pages. Full reference:
[docs/configuration.md](docs/configuration.md).

## Handling bot protection

```yaml
  - name: protected-shop
    fetcher: auto                 # http -> impersonate -> browser -> api, only when blocked
    proxies: ["${SHOP_PROXY}"]
```

| Tier | What it adds |
|---|---|
| `http` | Coherent browser headers, retries with backoff, rate limiting, proxy rotation |
| `impersonate` | A real Chrome TLS/HTTP2 fingerprint (`curl_cffi`) |
| `browser` | Headless Chromium: runs JS, clears self-resolving challenges, keeps cookies |
| `api` | A managed unblocking service, via a URL template |

This is tested end to end: against a local shop that serves a JavaScript
challenge, plain HTTP is stopped, and `auto` escalates to a real Chromium that
clears it and scrapes the catalogue.

It deliberately does **not** solve CAPTCHAs, respects `robots.txt` by default, and
fails with a clear "blocked" status instead of hammering a site. Details and
reasoning: [docs/anti-bot.md](docs/anti-bot.md).

## Alerts

Console, Slack, generic JSON webhook (Zapier / n8n / Make / your own API) and
SMTP email, with rules for minimum change and event types. See
[docs/configuration.md](docs/configuration.md#alerts).

## The dashboard

One filter row (time range, site, sort, search) scopes everything below it: KPI
tiles, a step-line price history with a crosshair tooltip and keyboard
navigation, a table-view twin of the chart, product and change tables, and a
scrape-health panel. Light and dark themes, responsive to phone width.

| Dark theme | Hover tooltip |
|---|---|
| ![Dashboard, dark theme](docs/img/dash-dark.png) | ![Chart tooltip](docs/img/dash-hover.png) |

The JSON API behind it is documented interactively at `/docs` when serving.

## Architecture

```
config -> runner -> fetchers -> crawler -> extract -> repository -> alerts
                                                          |
                                              SQLite / Postgres -> API -> dashboard
```

Prices are stored as integer cents; history is written only when price or stock
changes; a missing price is never treated as a change. See
[docs/architecture.md](docs/architecture.md) for the diagram and the reasoning
behind each decision.

## Tests

```bash
make test        # 153 tests
make lint
```

Unit tests for parsing, change detection, block detection and alert rules;
HTTP-semantics tests for retries, `Retry-After` and `robots.txt`; a real SQLite
database for storage; end-to-end runs against the simulator; and integration
tests that drive real headless Chromium through a JavaScript challenge. Browser
tests skip themselves if Chromium isn't installed, and CI runs them in a
dedicated job.

## Docker

```bash
cp config/sites.example.yaml config/sites.yaml
docker compose up -d                  # scraper + dashboard on :8000
PRICEWATCH_EXTRAS=stealth,browser PRICEWATCH_INSTALL_BROWSER=true docker compose build
```

Secrets (proxy credentials, API keys, webhooks) go in `.env` and are referenced
from the config as `${NAME}`. The compose file is validated; the image has not
yet been built in CI.

## Project layout

```
src/pricewatch/
  config.py  parsing.py  extract.py  crawler.py  changes.py  repository.py
  runner.py  cli.py  simulator.py  models.py  db.py  profiles.py
  fetchers/   http, impersonate, browser, api, escalating, blocks
  alerts/     rules, channels (console, slack, webhook, email)
  api/        JSON API + dashboard template
scripts/seed_demo.py     simulated dataset through the real pipeline
tests/  docs/  config/
```

## Limits

- Targets server-rendered or browser-renderable **listing pages**. It does not
  log in, and it does not follow product-detail pages (a natural extension).
- SQLite is the default; any SQLAlchemy URL works, but there are no migrations
  yet (tables are created on first run).
- Scrape only data you are permitted to, and check each site's terms.

## License

MIT
