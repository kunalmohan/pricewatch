# Configuration reference

pricewatch reads one YAML file (`config/sites.yaml`, or `--config` / `PRICEWATCH_CONFIG`).
Start from [`config/sites.example.yaml`](../config/sites.example.yaml) and validate with:

```bash
pricewatch validate -c config/sites.yaml
```

String values may reference environment variables: `${NAME}` or `${NAME:-default}`.
An unset variable with no default is an error, not an empty string.

## Top level

| Key | Default | Meaning |
|---|---|---|
| `database_url` | `sqlite:///data/pricewatch.db` | Any SQLAlchemy URL. For Postgres install the `postgres` extra. |
| `interval_minutes` | `60` | Gap between runs for `pricewatch watch`. |
| `user_agents` | 3 browser profiles | Rotated on failures. Matching client-hint headers are generated. |
| `proxies` | `[]` | Global proxy pool; a site's own `proxies` override it. Blank entries are ignored. |
| `browser_state_dir` | `data/browser_state` | Cookie storage for the browser fetcher. |
| `alerts` | console | See below. |
| `sites` | `[]` | See below. |

## Sites

| Key | Default | Meaning |
|---|---|---|
| `name` | required | Unique per config. |
| `enabled` | `true` | Disabled sites are skipped. |
| `start_urls` | required | One or more listing URLs. |
| `selectors` | required | See below. |
| `pagination.next_selector` | none | CSS selector for the "next page" link, ending in `::attr(href)`. |
| `pagination.max_pages` | `10` | Hard cap per start URL. Loops are also detected. |
| `currency` | `USD` | Used when the price text has no symbol or code. |
| `decimal_separator` | auto | Force `.` or `,` for ambiguous values like `1.299`. |
| `delay_seconds` | `1.0` | Minimum gap between requests; jittered, and widened after blocks. |
| `respect_robots` | `true` | Honour `robots.txt`. |
| `headers` | `{}` | Extra headers; override the generated profile. |
| `fetcher` | `http` | `http`, `impersonate`, `browser`, `api`, or `auto`. See [anti-bot.md](anti-bot.md). |
| `impersonate` | `chrome` | Browser profile for the `impersonate` fetcher (curl_cffi). |
| `proxies` | `[]` | Per-site proxy pool. |
| `unblocker.url_template` | none | Managed unblocker URL containing `{url}`. Required for `fetcher: api`. |
| `unblocker.headers` | `{}` | Headers sent to the unblocker. |
| `wait_for_selector` | none | Browser fetcher: wait for this element before reading. |
| `headless` | `true` | Browser fetcher: `false` shows the window. |
| `challenge_timeout_seconds` | `20` | Browser fetcher: how long to wait for an interstitial to clear. |

### Selectors

`item` selects each product card; the rest are evaluated **relative to the card**.

| Key | Required | Notes |
|---|---|---|
| `item` | yes | One match per product. |
| `name` | yes | |
| `price` | yes | Parsed from text: `£1,299.00`, `1.299,00 €`, `USD 49`. |
| `url` | no | Resolved against the page URL. Used as the product identity if no `sku`. |
| `sku` | no | Best identity when available. |
| `availability` | no | Text such as "Sold out" marks the item out of stock. |
| `image` | no | |

A selector with no `::` extracts all descendant text. Use `::attr(name)` for attributes:

```yaml
name: h3 a::attr(title)
url:  h3 a::attr(href)
price: p.price_color
```

Product identity is `sku`, else `url`, else `name`. Use `pricewatch check-site <name>` to see
exactly what a selector set extracts before storing anything.

## Alerts

```yaml
alerts:
  rules:
    min_change_pct: 5          # ignore moves smaller than 5%
    min_change_abs: 0          # and/or smaller than this amount
    notify_on: [drop, increase, back_in_stock]   # also: new, out_of_stock
  channels:
    - type: console
    - type: slack
      webhook_url: ${SLACK_WEBHOOK_URL}
    - type: webhook              # generic JSON POST (Zapier, n8n, Make, your API)
      url: https://example.com/hooks/pricewatch
      headers: {X-Api-Key: ${HOOK_KEY}}
    - type: email
      smtp_host: smtp.gmail.com
      username: you@gmail.com
      password: ${SMTP_PASSWORD}
      sender: you@gmail.com
      recipients: [you@gmail.com]
```

The webhook channel posts:

```json
{
  "source": "pricewatch",
  "alerts": [
    {"kind": "drop", "site": "acme", "product": "Blue Kettle", "url": "https://...",
     "currency": "USD", "old_price": 100.0, "new_price": 80.0, "change_pct": -20.0}
  ]
}
```
