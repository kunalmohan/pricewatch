"""SQLAlchemy ORM models.

Prices are stored as integer minor units (cents) to avoid float rounding.
Timestamps are naive UTC.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("site", "external_id", name="uq_product_site_extid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    site: Mapped[str] = mapped_column(String(100), index=True)
    external_id: Mapped[str] = mapped_column(String(1000))
    name: Mapped[str] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(2000))
    image_url: Mapped[str | None] = mapped_column(String(2000))
    currency: Mapped[str | None] = mapped_column(String(8))
    current_price_cents: Mapped[int | None]
    in_stock: Mapped[bool | None]
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_changed_at: Mapped[datetime] = mapped_column(default=utcnow)

    history: Mapped[list[PricePoint]] = relationship(
        back_populates="product", cascade="all, delete-orphan", order_by="PricePoint.observed_at"
    )


class PricePoint(Base):
    """One row each time a product's price or stock state changes (plus its first sighting)."""

    __tablename__ = "price_points"
    __table_args__ = (Index("ix_price_points_product_time", "product_id", "observed_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    price_cents: Mapped[int | None]
    currency: Mapped[str | None] = mapped_column(String(8))
    in_stock: Mapped[bool | None]
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))

    product: Mapped[Product] = relationship(back_populates="history")


class ChangeEvent(Base):
    __tablename__ = "change_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20), index=True)
    old_price_cents: Mapped[int | None]
    new_price_cents: Mapped[int | None]
    pct: Mapped[float | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    notified: Mapped[bool] = mapped_column(default=False)

    product: Mapped[Product] = relationship()


class Run(Base):
    """One scrape of one site; the audit trail used for monitoring and the dashboard."""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    site: Mapped[str] = mapped_column(String(100), index=True)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|ok|partial|failed
    pages: Mapped[int] = mapped_column(default=0)
    items_found: Mapped[int] = mapped_column(default=0)
    changes: Mapped[int] = mapped_column(default=0)
    errors: Mapped[list[str]] = mapped_column(JSON, default=list)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
