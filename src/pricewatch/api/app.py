"""Read-only JSON API and dashboard over the pricewatch database."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from pricewatch import __version__
from pricewatch.api.schemas import (
    ChangeOut,
    HistoryOut,
    PricePointOut,
    PriceSummary,
    ProductOut,
    RunOut,
    SiteStats,
    StatsOut,
    to_money,
)
from pricewatch.models import ChangeEvent, PricePoint, Product, Run, utcnow

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

Sort = Literal["recent", "name", "price_asc", "price_desc"]


def _product_out(p: Product) -> ProductOut:
    return ProductOut(
        id=p.id,
        site=p.site,
        name=p.name,
        url=p.url,
        image_url=p.image_url,
        currency=p.currency,
        price=to_money(p.current_price_cents),
        in_stock=p.in_stock,
        first_seen_at=p.first_seen_at,
        last_seen_at=p.last_seen_at,
        last_changed_at=p.last_changed_at,
    )


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


# Module-level so FastAPI can resolve it from string annotations (PEP 563).
Db = Annotated[Session, Depends(get_session)]


def create_app(session_factory: sessionmaker[Session]) -> FastAPI:
    app = FastAPI(
        title="pricewatch",
        version=__version__,
        description="Read-only API over tracked products, price history and scrape runs.",
    )
    app.state.session_factory = session_factory

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard(request: Request):
        return TEMPLATES.TemplateResponse(request, "dashboard.html", {"version": __version__})

    @app.get("/api/health")
    def health(db: Db) -> dict:
        db.execute(select(1))
        return {"status": "ok", "version": __version__}

    @app.get("/api/stats", response_model=StatsOut)
    def stats(
        db: Db,
        hours: Annotated[int, Query(ge=1, le=24 * 365, description="Change-count window.")] = 24,
        site: str | None = None,
    ) -> StatsOut:
        since = utcnow() - timedelta(hours=hours)
        kind_query = (
            select(ChangeEvent.kind, func.count())
            .join(Product)
            .where(ChangeEvent.created_at >= since)
            .group_by(ChangeEvent.kind)
        )
        if site:
            kind_query = kind_query.where(Product.site == site)
        kinds = dict(db.execute(kind_query).all())
        per_site = dict(db.execute(select(Product.site, func.count()).group_by(Product.site)).all())

        sites: list[SiteStats] = []
        for name in sorted(set(per_site) | set(db.scalars(select(Run.site).distinct()))):
            last = db.scalars(
                select(Run).where(Run.site == name).order_by(Run.started_at.desc()).limit(1)
            ).first()
            sites.append(
                SiteStats(
                    site=name,
                    products=per_site.get(name, 0),
                    last_status=last.status if last else None,
                    last_run_at=last.started_at if last else None,
                    last_items=last.items_found if last else None,
                )
            )
        return StatsOut(
            products=per_site.get(site, 0) if site else sum(per_site.values()),
            window_hours=hours,
            changes=kinds,
            sites=sites,
            generated_at=utcnow(),
        )

    @app.get("/api/products", response_model=list[ProductOut])
    def list_products(
        db: Db,
        site: str | None = None,
        q: Annotated[str | None, Query(description="Substring match on the product name.")] = None,
        in_stock: bool | None = None,
        sort: Sort = "recent",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[ProductOut]:
        query = select(Product)
        if site:
            query = query.where(Product.site == site)
        if q:
            like = f"%{q.strip()}%"
            query = query.where(or_(Product.name.ilike(like), Product.external_id.ilike(like)))
        if in_stock is not None:
            query = query.where(Product.in_stock.is_(in_stock))
        order = {
            "recent": Product.last_changed_at.desc(),
            "name": Product.name.asc(),
            "price_asc": Product.current_price_cents.asc(),
            "price_desc": Product.current_price_cents.desc(),
        }[sort]
        rows = db.scalars(query.order_by(order, Product.id).limit(limit).offset(offset))
        return [_product_out(p) for p in rows]

    @app.get("/api/products/{product_id}/history", response_model=HistoryOut)
    def product_history(product_id: int, db: Db) -> HistoryOut:
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(404, "product not found")
        points = db.scalars(
            select(PricePoint)
            .where(PricePoint.product_id == product_id)
            .order_by(PricePoint.observed_at, PricePoint.id)
        ).all()
        prices = [pt.price_cents for pt in points if pt.price_cents is not None]
        first = prices[0] if prices else None
        current = product.current_price_cents
        change = (
            round((current - first) / first * 100, 2)
            if first and current is not None
            else None
        )
        return HistoryOut(
            product=_product_out(product),
            summary=PriceSummary(
                current=to_money(current),
                lowest=to_money(min(prices)) if prices else None,
                highest=to_money(max(prices)) if prices else None,
                first=to_money(first),
                change_since_first_pct=change,
            ),
            points=[
                PricePointOut(
                    observed_at=pt.observed_at,
                    price=to_money(pt.price_cents),
                    in_stock=pt.in_stock,
                )
                for pt in points
            ],
        )

    @app.get("/api/changes", response_model=list[ChangeOut])
    def list_changes(
        db: Db,
        kind: str | None = None,
        site: str | None = None,
        hours: Annotated[int | None, Query(ge=1, description="Only the last N hours.")] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[ChangeOut]:
        query = select(ChangeEvent).join(Product)
        if hours:
            query = query.where(ChangeEvent.created_at >= utcnow() - timedelta(hours=hours))
        if kind:
            query = query.where(ChangeEvent.kind == kind)
        if site:
            query = query.where(Product.site == site)
        rows = db.scalars(
            query.order_by(ChangeEvent.created_at.desc(), ChangeEvent.id.desc()).limit(limit)
        )
        return [
            ChangeOut(
                id=e.id,
                created_at=e.created_at,
                kind=e.kind,
                product_id=e.product_id,
                product_name=e.product.name,
                site=e.product.site,
                currency=e.product.currency,
                old_price=to_money(e.old_price_cents),
                new_price=to_money(e.new_price_cents),
                pct=e.pct,
                notified=e.notified,
            )
            for e in rows
        ]

    @app.get("/api/runs", response_model=list[RunOut])
    def list_runs(
        db: Db,
        site: str | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 30,
    ) -> list[RunOut]:
        query = select(Run)
        if site:
            query = query.where(Run.site == site)
        rows = db.scalars(query.order_by(Run.started_at.desc(), Run.id.desc()).limit(limit))
        return [
            RunOut(
                id=r.id,
                site=r.site,
                status=r.status,
                started_at=r.started_at,
                finished_at=r.finished_at,
                pages=r.pages,
                items_found=r.items_found,
                changes=r.changes,
                errors=r.errors or [],
                warnings=r.warnings or [],
            )
            for r in rows
        ]

    return app
