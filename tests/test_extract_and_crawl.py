from pricewatch.config import SiteConfig
from pricewatch.crawler import crawl_site
from pricewatch.extract import extract_items, find_next_page
from pricewatch.fetchers import BlockedByRobots, FetchError, FetchResult

PAGE1 = """
<html><body>
  <div class="card"><a class="t" href="/p/1" title="Widget">Widget</a>
    <span class="price">£10.50</span><span class="stock">In stock</span></div>
  <div class="card"><a class="t" href="/p/2" title="Gadget">Gadget</a>
    <span class="price">£1,200.00</span><span class="stock">Sold out</span></div>
  <div class="card"><a class="t" href="/p/3" title="Free thing">Free thing</a>
    <span class="price">ask us</span></div>
  <ul><li class="next"><a href="/page/2">next</a></li></ul>
</body></html>
"""
PAGE2 = """
<div class="card"><a class="t" href="/p/4">Thing  <b>Four</b></a><span class="price">$4</span></div>
"""

SITE = SiteConfig.model_validate(
    {
        "name": "shop",
        "currency": "GBP",
        "start_urls": ["https://shop.test/page/1"],
        "selectors": {
            "item": ".card",
            "name": "a.t",
            "price": ".price",
            "url": "a.t::attr(href)",
            "availability": ".stock",
        },
        "pagination": {"next_selector": "li.next a::attr(href)", "max_pages": 5},
    }
)


class FakeFetcher:
    def __init__(self, pages: dict[str, str | Exception]):
        self.pages, self.calls = pages, []

    def fetch(self, url):
        self.calls.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return FetchResult(url=url, final_url=url, status=200, text=page)

    def close(self): ...


def test_extract_items_fields():
    items = extract_items(PAGE1, "https://shop.test/page/1", SITE)
    assert [i.name for i in items] == ["Widget", "Gadget", "Free thing"]
    widget, gadget, free = items
    assert widget.price_cents == 1050 and widget.currency == "GBP"
    assert widget.url == "https://shop.test/p/1"
    assert widget.external_id == "https://shop.test/p/1"
    assert widget.in_stock is True
    assert gadget.price_cents == 120000 and gadget.in_stock is False
    assert free.price_cents is None


def test_text_selector_joins_nested_text_and_collapses_whitespace():
    (item,) = extract_items(PAGE2, "https://shop.test/", SITE)
    assert item.name == "Thing Four"
    assert item.currency == "USD"  # symbol in the text wins over the site default


def test_find_next_page_resolves_relative_url():
    assert find_next_page(PAGE1, "https://shop.test/page/1", SITE) == "https://shop.test/page/2"
    assert find_next_page(PAGE2, "https://shop.test/page/2", SITE) is None


def test_crawl_follows_pagination():
    f = FakeFetcher({"https://shop.test/page/1": PAGE1, "https://shop.test/page/2": PAGE2})
    res = crawl_site(SITE, f)
    assert res.ok and res.pages == 2 and len(res.items) == 4


def test_crawl_stops_on_pagination_loop():
    looping = PAGE1.replace("/page/2", "/page/1")
    f = FakeFetcher({"https://shop.test/page/1": looping})
    res = crawl_site(SITE, f)
    assert res.pages == 1 and f.calls == ["https://shop.test/page/1"]


def test_crawl_respects_max_pages():
    pagination = SITE.pagination.model_copy(update={"max_pages": 1})
    site = SITE.model_copy(update={"pagination": pagination})
    f = FakeFetcher({"https://shop.test/page/1": PAGE1})
    assert crawl_site(site, f).pages == 1


def test_crawl_records_errors_without_raising():
    f = FakeFetcher({"https://shop.test/page/1": FetchError("HTTP 500")})
    res = crawl_site(SITE, f)
    assert not res.ok and "HTTP 500" in res.errors[0]


def test_crawl_records_robots_block():
    f = FakeFetcher({"https://shop.test/page/1": BlockedByRobots("nope")})
    assert crawl_site(SITE, f).errors == ["nope"]


def test_crawl_warns_when_no_products_match():
    f = FakeFetcher({"https://shop.test/page/1": "<html>captcha</html>"})
    res = crawl_site(SITE, f)
    assert res.ok and res.items == [] and "no products matched" in res.warnings[0]


def test_crawl_dedupes_items_across_pages():
    f = FakeFetcher({"https://shop.test/page/1": PAGE1, "https://shop.test/page/2": PAGE1})
    assert len(crawl_site(SITE, f).items) == 3
