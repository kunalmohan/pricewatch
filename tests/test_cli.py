import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from pricewatch import cli
from pricewatch.fetchers import HttpFetcher
from pricewatch.simulator import create_app

runner = CliRunner()

CONFIG = """
database_url: sqlite:///{db}
sites:
  - name: mockshop
    start_urls: ["http://shop.test/shop"]
    delay_seconds: 0
    respect_robots: false
    selectors:
      item: .product
      name: a.title
      price: .price
      url: a.title::attr(href)
      sku: .sku
      availability: .stock
    pagination:
      next_selector: a[rel=next]::attr(href)
"""


@pytest.fixture
def config_file(tmp_path):
    path = tmp_path / "sites.yaml"
    path.write_text(CONFIG.format(db=tmp_path / "cli.db"))
    return path


@pytest.fixture(autouse=True)
def offline_shop(monkeypatch):
    """Route all CLI fetching to the in-process simulator."""
    client = TestClient(create_app(n_products=25, seed=3), base_url="http://shop.test")

    def factory(site, settings):
        return HttpFetcher(site, settings, client=client)

    monkeypatch.setattr(cli, "build_fetcher", factory)
    monkeypatch.setattr("pricewatch.runner.build_fetcher", factory)


def test_version():
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0 and result.stdout.strip()


def test_validate_ok(config_file):
    result = runner.invoke(cli.app, ["validate", "-c", str(config_file)])
    assert result.exit_code == 0 and "mockshop" in result.stdout


def test_missing_config_exits_2(tmp_path):
    result = runner.invoke(cli.app, ["validate", "-c", str(tmp_path / "nope.yaml")])
    assert result.exit_code == 2 and "Config not found" in result.stdout


def test_invalid_config_exits_2(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("sites: [{name: x}]")
    result = runner.invoke(cli.app, ["validate", "-c", str(bad)])
    assert result.exit_code == 2 and "Invalid config" in result.stdout


def test_check_site_shows_items_without_db(config_file, tmp_path):
    result = runner.invoke(cli.app, ["check-site", "mockshop", "-c", str(config_file)])
    assert result.exit_code == 0 and "10 items" in result.stdout
    assert not (tmp_path / "cli.db").exists()


def test_check_site_unknown_name(config_file):
    result = runner.invoke(cli.app, ["check-site", "nope", "-c", str(config_file)])
    assert result.exit_code == 2


def test_run_then_products_and_changes(config_file):
    run = runner.invoke(cli.app, ["run", "-c", str(config_file)])
    assert run.exit_code == 0, run.stdout
    assert "mockshop" in run.stdout and "ok" in run.stdout

    listing = runner.invoke(cli.app, ["products", "-c", str(config_file)])
    assert listing.exit_code == 0 and "Products" in listing.stdout

    events = runner.invoke(cli.app, ["changes", "-c", str(config_file)])
    assert events.exit_code == 0 and "new" in events.stdout
