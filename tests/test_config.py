import pytest
from pydantic import ValidationError

from pricewatch.config import Settings, expand_env, load_settings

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


def test_expand_env_substitutes_and_defaults():
    env = {"KEY": "abc"}
    data = {"a": "x-${KEY}", "b": ["${MISSING:-fallback}"], "c": {"d": "${KEY}"}, "n": 5}
    assert expand_env(data, env) == {"a": "x-abc", "b": ["fallback"], "c": {"d": "abc"}, "n": 5}


def test_expand_env_unset_variable_is_an_error():
    with pytest.raises(ValueError, match="NOPE is not set"):
        expand_env("${NOPE}", {})


def test_load_settings_expands_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOP_PROXY", "http://user:pw@proxy.test:8080")
    p = tmp_path / "c.yaml"
    p.write_text(
        "sites:\n  - name: shop\n    start_urls: [https://x.test/]\n"
        "    proxies: ['${SHOP_PROXY}']\n    selectors: {item: .p, name: .n, price: .c}\n"
    )
    assert load_settings(p).sites[0].proxies == ["http://user:pw@proxy.test:8080"]


def test_api_fetcher_requires_unblocker():
    bad = {**SITE, "fetcher": "api"}
    with pytest.raises(ValidationError, match="requires an 'unblocker'"):
        Settings.model_validate({"sites": [bad]})


def test_unblocker_template_needs_url_placeholder():
    bad = {**SITE, "fetcher": "api", "unblocker": {"url_template": "https://api.test/?k=1"}}
    with pytest.raises(ValidationError, match="must contain"):
        Settings.model_validate({"sites": [bad]})


def test_blank_proxies_from_unset_env_are_dropped(tmp_path, monkeypatch):
    monkeypatch.delenv("SHOP_PROXY", raising=False)
    p = tmp_path / "c.yaml"
    p.write_text(
        "proxies: ['${GLOBAL_PROXY:-}']\nsites:\n  - name: shop\n    start_urls: [https://x.test/]\n"
        "    proxies: ['${SHOP_PROXY:-}', ' http://p:1 ']\n"
        "    selectors: {item: .p, name: .n, price: .c}\n"
    )
    s = load_settings(p)
    assert s.proxies == [] and s.sites[0].proxies == ["http://p:1"]
