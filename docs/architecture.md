# Architecture

pricewatch is a small pipeline with one job per module. Each stage can be tested
and replaced on its own.

```mermaid
flowchart LR
    CFG[/"sites.yaml<br/>(selectors, alerts)"/] --> RUN

    subgraph Scrape cycle
        RUN["runner<br/>one thread per site"] --> FETCH
        FETCH["fetchers<br/>http / impersonate / browser / api / auto"] --> CRAWL
        CRAWL["crawler<br/>pagination, loop guard"] --> EXTRACT
        EXTRACT["extract<br/>CSS selectors, price parsing"] --> REPO
        REPO["repository<br/>upsert, detect changes"] --> ALERT
        ALERT["alerts<br/>rules, Slack / email / webhook"]
    end

    REPO <--> DB[("SQLite / Postgres<br/>products, price_points,<br/>change_events, runs")]
    DB --> API["FastAPI<br/>JSON API"]
    API --> DASH["Dashboard<br/>(single HTML page)"]
    SIM["simulator<br/>mock shop + bot walls"] -.->|demo and tests| FETCH
```

## Modules

| Module | Responsibility |
|---|---|
| `config` | Typed, validated YAML (pydantic). `${ENV}` expansion keeps secrets out of files. |
| `fetchers/` | Turn a URL into HTML. One interface (`fetch`/`close`), five implementations. |
| `fetchers/blocks` | Decide whether a response is real content or bot protection. |
| `crawler` | Walk a site's listing pages, follow "next", stop on loops, collect items. |
| `extract` | Selector-driven extraction of name, price, URL, SKU, stock from one page. |
| `parsing` | `"€ 1.299,00"` to `Decimal`, across currencies and number formats. |
| `changes` | Pure function: previous state + new observation gives change events. |
| `repository` | Persist observations, write history only when something changed. |
| `alerts/` | Filter events by user rules, deliver one digest per channel. |
| `runner` | Orchestrate a cycle across sites, isolating failures. |
| `api/` | Read-only JSON API and the dashboard page. |
| `simulator` | A mock shop whose prices move and which can impersonate bot protection. |

## Data model

```
products       one row per (site, external_id); current price, stock, timestamps
price_points   one row per CHANGE of price or stock (plus the first sighting)
change_events  new / drop / increase / back_in_stock / out_of_stock, with old/new/pct
runs           one row per site per cycle: status, pages, items, errors, warnings
```

Prices are stored as **integer cents**, never floats, so there is no rounding drift.

## Design decisions

**Selectors in config, not code.** Adding a competitor is a YAML entry. The
`check-site` command dry-runs a site and prints what would be stored, which is
the tight loop you want while writing selectors.

**History is written on change only.** A stable catalogue scraped hourly would
otherwise add one row per product per hour for no information. `last_seen_at`
still proves the product was checked. The cost is that "time at a given price"
is derived (the dashboard draws a step line), which is also the honest picture.

**A missing price is not a change.** Sites hide prices on sold-out items. Treating
that as "price became null" would produce false alerts and corrupt history, so
the last known price is kept and only the stock change is recorded.

**Blocks are detected, not assumed.** A challenge page can arrive as HTTP 200.
Without detection it would be parsed as a catalogue with zero products, or worse,
stored. Detection drives retries, slow-downs and escalation (see
[anti-bot.md](anti-bot.md)).

**Failures are data.** The crawler records errors instead of raising; the runner
catches crashes per site. One broken site, bad page or dead proxy never stops the
others, and every failure lands in `runs` where the dashboard shows it. A page
that returns 200 but yields zero products raises a warning, since that nearly
always means the markup changed.

**Alert digests, and a failing channel can't hurt the run.** One message per
channel per run, not one per product. If Slack is down, email still goes out and
the scrape still commits.

**Late-bound dependencies.** The runner resolves its default fetcher factory at
call time and accepts an injected one, which is how the end-to-end tests run the
whole pipeline against the in-process simulator without a network.

## Testing strategy

| Layer | How |
|---|---|
| Pure logic (parsing, changes, block detection, rules) | Table-driven unit tests |
| Fetchers | `respx` mocks for HTTP semantics (retries, `Retry-After`, robots.txt) |
| Storage | Real SQLite in a temp dir, no mocks |
| Pipeline | End to end against the simulator, asserting on database contents |
| Anti-block | Real headless Chromium against a local server that serves a JS challenge |
| API | `TestClient` over a seeded database |

Browser tests skip themselves when Chromium isn't installed, so the suite stays
fast and green on a fresh checkout and CI runs them in a dedicated job.
