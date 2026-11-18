"""Command-line interface."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from pricewatch import __version__
from pricewatch.alerts import format_money
from pricewatch.config import Settings, load_settings
from pricewatch.crawler import crawl_site
from pricewatch.db import init_db, make_engine, make_session_factory
from pricewatch.fetchers import build_fetcher
from pricewatch.models import ChangeEvent, Product
from pricewatch.runner import RunSummary, run_all

app = typer.Typer(help="Config-driven price & competitor monitoring.", no_args_is_help=True)
console = Console()

ConfigOpt = Annotated[
    Path,
    typer.Option("--config", "-c", envvar="PRICEWATCH_CONFIG", help="Path to the YAML config."),
]


def _load(config: Path) -> Settings:
    try:
        return load_settings(config)
    except FileNotFoundError:
        console.print(f"[red]Config not found:[/] {config}\n"
                      "Copy config/sites.example.yaml to config/sites.yaml to get started.")
        raise typer.Exit(2) from None
    except ValidationError as exc:
        console.print(f"[red]Invalid config:[/] {config}\n{exc}")
        raise typer.Exit(2) from None


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _summary_table(results: list[RunSummary]) -> Table:
    table = Table(title="Run summary")
    for col in ("site", "status", "items", "pages", "changes", "alerts"):
        table.add_column(col, justify="left" if col in {"site", "status"} else "right")
    for r in results:
        style = {"ok": "green", "partial": "yellow", "failed": "red"}.get(r.status, "")
        table.add_row(r.site, f"[{style}]{r.status}[/]", str(r.items), str(r.pages),
                      str(r.changes), str(r.alerts_sent))
    return table


def _version_callback(value: bool) -> None:
    if value:
        console.print(__version__)
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool, typer.Option("--version", callback=_version_callback, is_eager=True)
    ] = False,
) -> None:
    """Config-driven price & competitor monitoring."""


@app.command()
def validate(config: ConfigOpt = Path("config/sites.yaml")) -> None:
    """Validate the config file and list the sites it defines."""
    settings = _load(config)
    for site in settings.sites:
        flag = "[green]on [/]" if site.enabled else "[dim]off[/]"
        console.print(f"{flag} {site.name}  ({len(site.start_urls)} start url(s), {site.fetcher})")
    console.print(f"[green]OK[/]: {len(settings.sites)} site(s), "
                  f"{len(settings.alerts.channels)} alert channel(s)")


@app.command("check-site")
def check_site(
    site_name: Annotated[str, typer.Argument(help="Site name from the config.")],
    config: ConfigOpt = Path("config/sites.yaml"),
    limit: Annotated[int, typer.Option(help="Rows to show.")] = 10,
    max_pages: Annotated[int, typer.Option(help="Pages to fetch (keeps this quick).")] = 1,
    verbose: bool = False,
) -> None:
    """Dry-run one site: fetch and extract without touching the database.

    Use this while writing selectors to see exactly what would be stored.
    """
    _setup_logging(verbose)
    settings = _load(config)
    site = next((s for s in settings.sites if s.name == site_name), None)
    if site is None:
        console.print(f"[red]No site named {site_name!r}.[/] "
                      f"Known: {', '.join(s.name for s in settings.sites)}")
        raise typer.Exit(2)

    site = site.model_copy(
        update={"pagination": site.pagination.model_copy(update={"max_pages": max_pages})}
    )
    fetcher = build_fetcher(site, settings)
    try:
        result = crawl_site(site, fetcher)
    finally:
        fetcher.close()

    table = Table(title=f"{site.name}: {len(result.items)} items from {result.pages} page(s)")
    for col in ("name", "price", "stock", "id"):
        table.add_column(col, overflow="ellipsis", max_width=48)
    for it in result.items[:limit]:
        stock = {True: "yes", False: "no", None: "?"}[it.in_stock]
        table.add_row(it.name, format_money(it.price_cents, it.currency), stock, it.external_id)
    console.print(table)
    for w in result.warnings:
        console.print(f"[yellow]warning:[/] {w}")
    for e in result.errors:
        console.print(f"[red]error:[/] {e}")
    if result.errors or not result.items:
        raise typer.Exit(1)


@app.command()
def run(
    config: ConfigOpt = Path("config/sites.yaml"),
    site: Annotated[
        list[str] | None, typer.Option("--site", "-s", help="Only these sites.")
    ] = None,
    verbose: bool = False,
) -> None:
    """Scrape every enabled site once."""
    _setup_logging(verbose)
    settings = _load(config)
    engine = make_engine(settings.database_url)
    init_db(engine)
    results = run_all(settings, make_session_factory(engine), only=set(site) if site else None)
    if not results:
        console.print("[yellow]Nothing to run (no enabled sites matched).[/]")
        raise typer.Exit(1)
    console.print(_summary_table(results))
    for r in results:
        for msg in [*r.errors, *r.warnings]:
            console.print(f"[dim]{r.site}:[/] {msg}")
    if all(r.status == "failed" for r in results):
        raise typer.Exit(1)


@app.command()
def watch(
    config: ConfigOpt = Path("config/sites.yaml"),
    interval: Annotated[
        int | None, typer.Option(help="Minutes between runs (default: config).")
    ] = None,
    verbose: bool = False,
) -> None:
    """Scrape on a schedule until interrupted."""
    _setup_logging(verbose)
    settings = _load(config)
    minutes = interval or settings.interval_minutes
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    console.print(
        f"Watching {len(settings.enabled_sites())} site(s) every {minutes} min. Ctrl+C to stop."
    )
    try:
        while True:
            started = time.monotonic()
            console.print(_summary_table(run_all(settings, factory)))
            sleep_for = max(0.0, minutes * 60 - (time.monotonic() - started))
            time.sleep(sleep_for)
    except KeyboardInterrupt:
        console.print("\nStopped.")


@app.command()
def products(
    config: ConfigOpt = Path("config/sites.yaml"),
    site: Annotated[str | None, typer.Option("--site", "-s")] = None,
    limit: int = 20,
) -> None:
    """Show tracked products, biggest recent movers first."""
    settings = _load(config)
    factory = make_session_factory(make_engine(settings.database_url))
    with factory() as session:
        q = select(Product).order_by(Product.last_changed_at.desc()).limit(limit)
        if site:
            q = q.where(Product.site == site)
        rows = session.scalars(q).all()
        total = session.scalar(select(func.count()).select_from(Product))
        table = Table(title=f"Products ({len(rows)} of {total})")
        for col in ("site", "name", "price", "stock", "last change"):
            table.add_column(col, overflow="ellipsis", max_width=44)
        for p in rows:
            table.add_row(p.site, p.name, format_money(p.current_price_cents, p.currency),
                          {True: "yes", False: "no", None: "?"}[p.in_stock],
                          p.last_changed_at.strftime("%Y-%m-%d %H:%M"))
        console.print(table)


@app.command()
def changes(
    config: ConfigOpt = Path("config/sites.yaml"),
    limit: int = 20,
) -> None:
    """Show the most recent detected changes."""
    settings = _load(config)
    factory = make_session_factory(make_engine(settings.database_url))
    with factory() as session:
        rows = session.scalars(
            select(ChangeEvent).order_by(ChangeEvent.created_at.desc()).limit(limit)
        ).all()
        table = Table(title="Recent changes")
        for col in ("when", "kind", "product", "old", "new", "%"):
            table.add_column(col, overflow="ellipsis", max_width=44)
        for e in rows:
            cur = e.product.currency
            table.add_row(
                e.created_at.strftime("%Y-%m-%d %H:%M"), e.kind, e.product.name,
                format_money(e.old_price_cents, cur), format_money(e.new_price_cents, cur),
                "" if e.pct is None else f"{e.pct:+.1f}",
            )
        console.print(table)


@app.command()
def serve(
    config: ConfigOpt = Path("config/sites.yaml"),
    host: str = "127.0.0.1",
    port: int = 8000,
) -> None:
    """Serve the dashboard and read-only JSON API (docs at /docs)."""
    import uvicorn

    from pricewatch.api.app import create_app

    settings = _load(config)
    engine = make_engine(settings.database_url)
    init_db(engine)
    console.print(f"Dashboard on [bold]http://{host}:{port}[/]  (API docs: /docs)")
    uvicorn.run(create_app(make_session_factory(engine)), host=host, port=port, log_level="warning")


@app.command()
def simulate(
    host: str = "127.0.0.1",
    port: int = 8001,
    products_: Annotated[int, typer.Option("--products")] = 40,
    protection: Annotated[
        str, typer.Option(help="Simulated bot defence: none | js_challenge | block_all.")
    ] = "none",
) -> None:
    """Run the mock shop (prices change via POST /admin/tick) for demos and tests."""
    import uvicorn

    from pricewatch.simulator import create_app

    if protection not in {"none", "js_challenge", "block_all"}:
        console.print(
            f"[red]Unknown protection {protection!r}.[/] Use none, js_challenge or block_all."
        )
        raise typer.Exit(2)
    app_ = create_app(n_products=products_, protection=protection)  # type: ignore[arg-type]
    uvicorn.run(app_, host=host, port=port, log_level="warning")


if __name__ == "__main__":  # pragma: no cover
    app()
