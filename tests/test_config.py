import pytest
from pydantic import ValidationError

from pricewatch.config import Settings, load_settings

SITE = {
    "name": "shop",
    "start_urls": ["https://example.com/"],
    "selectors": {"item": ".p", "name": ".n", "price": ".c"},
}


def test_minimal_site_gets_defaults():
    s = Settings.model_validate({"sites": [SITE]})
    site = s.sites[0]
    assert site.fetcher == "http"
    assert site.respect_robots is True
    assert s.alerts.channels[0].type == "console"


def test_duplicate_site_names_rejected():
    with pytest.raises(ValidationError, match="duplicate site names"):
        Settings.model_validate({"sites": [SITE, SITE]})


def test_start_urls_required():
    bad = {**SITE, "start_urls": []}
    with pytest.raises(ValidationError):
        Settings.model_validate({"sites": [bad]})


def test_enabled_sites_filters_disabled():
    s = Settings.model_validate({"sites": [SITE, {**SITE, "name": "off", "enabled": False}]})
    assert [x.name for x in s.enabled_sites()] == ["shop"]


def test_load_settings_from_yaml(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        "interval_minutes: 15\nsites:\n  - name: shop\n    start_urls: [https://x.test/]\n"
        "    selectors: {item: .p, name: .n, price: .c}\n"
    )
    s = load_settings(p)
    assert s.interval_minutes == 15
    assert s.sites[0].name == "shop"
