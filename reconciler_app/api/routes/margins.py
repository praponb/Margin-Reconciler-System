from __future__ import annotations

import io
import math
import uuid
from collections import Counter
from datetime import date
from zoneinfo import ZoneInfo

import polars as pl
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from reconciler_app.api.deps import get_session
from reconciler_app.api.schemas import (
    MarginAnalytics,
    MarginHistogramBin,
    MarginPage,
    MarginRow,
    PayoutAuditRow,
    SummaryRow,
    UnmappedSkuRow,
)
from reconciler_app.core.canonical_mapping import CANCELLED_STATUS_KEYWORDS, RETURN_REFUND_STATUS_KEYWORDS
from reconciler_app.core.config import get_settings
from reconciler_app.core.engine import STATUSES
from reconciler_app.db import repositories as repo
from reconciler_app.db.models import FactOrder, FactOrderItem, FactSettlement
from reconciler_app.db.models import FactSkuMargin as M

router = APIRouter(tags=["margins"])

EXCEPTION_STATUSES = (
    "UNMAPPED_SKU",
    "RETURNED_REFUNDED",
    "PENDING_PAYOUT",
    "LOSS_MAKING",
    "SHIPPING_OVERCHARGE",
)


class MarginFilters:
    def __init__(
        self,
        merchant_id: uuid.UUID = Query(...),
        channel: str | None = None,
        status: list[str] | None = Query(None),
        sku: str | None = None,
        order_id: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ):
        self.merchant_id = merchant_id
        self.channel = channel
        self.status = status
        self.sku = sku
        self.order_id = order_id
        self.date_from = date_from
        self.date_to = date_to

    def conditions(self, default_statuses: tuple[str, ...] | None = None) -> list:
        conds = [M.merchant_id == self.merchant_id]
        if self.channel:
            conds.append(M.channel == self.channel.upper())
        statuses = self.status or default_statuses
        if statuses:
            conds.append(M.reconcile_status.in_(statuses))
        if self.sku:
            conds.append(M.internal_sku.ilike(f"%{self.sku}%"))
        if self.order_id:
            conds.append(M.channel_order_id == self.order_id)
        start, end = repo.local_day_bounds(self.date_from, self.date_to)
        if start:
            conds.append(M.order_date >= start)
        if end:
            conds.append(M.order_date < end)
        return conds


def _as_row(m: M) -> MarginRow:
    row = MarginRow.model_validate(m)
    row.order_date = repo.as_utc(m.order_date).astimezone(ZoneInfo(get_settings().local_timezone))
    return row


def _page(session: Session, conds: list, limit: int, offset: int, order_by) -> MarginPage:
    total = session.scalar(select(func.count()).select_from(M).where(*conds)) or 0
    rows = session.scalars(select(M).where(*conds).order_by(*order_by).limit(limit).offset(offset))
    return MarginPage(total=total, limit=limit, offset=offset, rows=[_as_row(r) for r in rows])


@router.get("/margins", response_model=MarginPage)
def margins(
    filters: MarginFilters = Depends(),
    limit: int = Query(100, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    return _page(session, filters.conditions(), limit, offset, (M.order_date.desc(), M.channel_order_id))


@router.get("/exceptions", response_model=MarginPage)
def exceptions(
    filters: MarginFilters = Depends(),
    limit: int = Query(100, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    """Exception queue: every non-HEALTHY line, worst profit first."""
    conds = filters.conditions(default_statuses=EXCEPTION_STATUSES)
    return _page(session, conds, limit, offset, (M.net_profit.asc(), M.order_date.desc()))


@router.get("/margins/summary", response_model=list[SummaryRow])
def summary(filters: MarginFilters = Depends(), session: Session = Depends(get_session)):
    """P&L by channel and internal SKU."""
    fees = M.allocated_commission + M.allocated_service_fee + M.allocated_transaction
    stmt = (
        select(
            M.channel,
            M.internal_sku,
            func.count().label("lines"),
            func.sum(M.quantity).label("quantity"),
            func.sum(M.gross_revenue).label("gross_revenue"),
            func.sum(M.total_cogs).label("total_cogs"),
            func.sum(M.total_packaging).label("total_packaging"),
            func.sum(fees).label("total_fees"),
            func.sum(M.allocated_shipping_gap).label("shipping_gap"),
            func.sum(M.net_profit).label("net_profit"),
        )
        .where(*filters.conditions())
        .group_by(M.channel, M.internal_sku)
        .order_by(func.sum(M.net_profit).asc())
    )
    out = []
    for r in session.execute(stmt).mappings():
        revenue = float(r["gross_revenue"] or 0)
        profit = float(r["net_profit"] or 0)
        out.append(
            SummaryRow(
                **{
                    k: (float(v) if k not in ("channel", "internal_sku", "lines", "quantity") else v)
                    for k, v in r.items()
                },
                net_margin_pct=round(profit / revenue * 100, 2) if revenue > 0 else 0.0,
            )
        )
    return out


@router.get("/margins/analytics", response_model=MarginAnalytics)
def analytics(
    filters: MarginFilters = Depends(),
    bin_step: float = Query(10.0, gt=0, le=100),
    session: Session = Depends(get_session),
):
    """Exact status counts and margin distribution histogram across all matching lines."""
    conds = filters.conditions()
    raw_counts = dict(
        session.execute(
            select(M.reconcile_status, func.count()).where(*conds).group_by(M.reconcile_status)
        ).all()
    )
    status_counts = {s: int(raw_counts.get(s, 0)) for s in STATUSES}
    total_lines = sum(status_counts.values())

    margins_pct = session.scalars(select(M.net_margin_pct).where(*conds, M.gross_revenue > 0)).all()
    bins: Counter[float] = Counter()
    for val in margins_pct:
        f = float(val)
        b_start = math.floor(f / bin_step) * bin_step
        bins[b_start] += 1
    histogram = [
        MarginHistogramBin(bin_start=round(b, 2), bin_end=round(b + bin_step, 2), count=c)
        for b, c in sorted(bins.items())
    ]
    return MarginAnalytics(total_lines=total_lines, status_counts=status_counts, margin_histogram=histogram)


@router.get("/margins/unmapped-skus", response_model=list[UnmappedSkuRow])
def unmapped_skus(
    merchant_id: uuid.UUID = Query(...),
    channel: str | None = None,
    session: Session = Depends(get_session),
):
    """Aggregated unmapped SKUs across all reconciled lines (no 5,000-row cap)."""
    conds = [M.merchant_id == merchant_id, M.reconcile_status == "UNMAPPED_SKU"]
    if channel:
        conds.append(M.channel == channel.upper())
    stmt = (
        select(
            M.channel,
            M.internal_sku.label("channel_sku"),
            func.count().label("lines"),
            func.sum(M.gross_revenue).label("revenue"),
        )
        .where(*conds)
        .group_by(M.channel, M.internal_sku)
        .order_by(func.sum(M.gross_revenue).desc())
    )
    return [
        UnmappedSkuRow(
            channel=r["channel"],
            channel_sku=r["channel_sku"],
            lines=int(r["lines"]),
            revenue=float(r["revenue"] or 0.0),
        )
        for r in session.execute(stmt).mappings()
    ]


@router.get("/margins/payout-audit", response_model=list[PayoutAuditRow])
def payout_audit(
    merchant_id: uuid.UUID = Query(...),
    channel: str | None = None,
    order_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    only_mismatches: bool = True,
    min_variance: float = Query(0.05, ge=0),
    limit: int = Query(500, ge=1, le=5000),
    session: Session = Depends(get_session),
):
    """Compare expected order payout (revenue + credits - fees - actual shipping) vs net_payout_amount."""
    conds = [FactOrder.merchant_id == merchant_id]
    if channel:
        conds.append(FactOrder.channel == channel.upper())
    if order_id:
        conds.append(FactOrder.channel_order_id == order_id)
    start, end = repo.local_day_bounds(date_from, date_to)
    if start:
        conds.append(FactOrder.order_date >= start)
    if end:
        conds.append(FactOrder.order_date < end)

    item_subq = (
        select(
            FactOrderItem.order_id,
            func.sum(FactOrderItem.subtotal).label("gross_revenue"),
        )
        .group_by(FactOrderItem.order_id)
        .subquery()
    )
    settle_subq = (
        select(
            FactSettlement.merchant_id,
            FactSettlement.channel,
            FactSettlement.channel_order_id,
            func.max(FactSettlement.settlement_date).label("settlement_date"),
            func.sum(FactSettlement.commission_fee).label("commission_fee"),
            func.sum(FactSettlement.transaction_fee).label("transaction_fee"),
            func.sum(FactSettlement.service_fee).label("service_fee"),
            func.sum(FactSettlement.shipping_fee_paid_by_buyer).label("shipping_fee_paid_by_buyer"),
            func.sum(FactSettlement.actual_shipping_fee_charged).label("actual_shipping_fee_charged"),
            func.sum(FactSettlement.voucher_platform_subsidy).label("voucher_platform_subsidy"),
            func.sum(FactSettlement.net_payout_amount).label("net_payout_amount"),
        )
        .where(FactSettlement.merchant_id == merchant_id)
        .group_by(FactSettlement.merchant_id, FactSettlement.channel, FactSettlement.channel_order_id)
        .subquery()
    )
    stmt = (
        select(
            FactOrder.channel,
            FactOrder.channel_order_id,
            FactOrder.order_date,
            FactOrder.order_status,
            item_subq.c.gross_revenue,
            settle_subq.c.settlement_date,
            settle_subq.c.commission_fee,
            settle_subq.c.transaction_fee,
            settle_subq.c.service_fee,
            settle_subq.c.shipping_fee_paid_by_buyer,
            settle_subq.c.actual_shipping_fee_charged,
            settle_subq.c.voucher_platform_subsidy,
            settle_subq.c.net_payout_amount,
        )
        .join(item_subq, item_subq.c.order_id == FactOrder.order_id)
        .join(
            settle_subq,
            and_(
                settle_subq.c.merchant_id == FactOrder.merchant_id,
                settle_subq.c.channel == FactOrder.channel,
                settle_subq.c.channel_order_id == FactOrder.channel_order_id,
            ),
        )
        .where(*conds)
    )
    tz = ZoneInfo(get_settings().local_timezone)
    excluded = CANCELLED_STATUS_KEYWORDS + RETURN_REFUND_STATUS_KEYWORDS
    out: list[PayoutAuditRow] = []
    for r in session.execute(stmt).mappings():
        st = (r["order_status"] or "").lower()
        if any(k in st for k in excluded):
            continue
        gross = float(r["gross_revenue"] or 0.0)
        buyer_ship = float(r["shipping_fee_paid_by_buyer"] or 0.0)
        voucher = float(r["voucher_platform_subsidy"] or 0.0)
        fees = (
            float(r["commission_fee"] or 0.0)
            + float(r["transaction_fee"] or 0.0)
            + float(r["service_fee"] or 0.0)
        )
        actual_ship = float(r["actual_shipping_fee_charged"] or 0.0)
        net_payout = float(r["net_payout_amount"] or 0.0)
        expected = round(gross + buyer_ship + voucher - fees - actual_ship, 4)
        variance = round(expected - net_payout, 4)
        if only_mismatches and abs(variance) < min_variance:
            continue
        out.append(
            PayoutAuditRow(
                channel=r["channel"],
                channel_order_id=r["channel_order_id"],
                order_date=repo.as_utc(r["order_date"]).astimezone(tz),
                settlement_date=r["settlement_date"],
                gross_revenue=round(gross, 4),
                shipping_fee_paid_by_buyer=round(buyer_ship, 4),
                voucher_platform_subsidy=round(voucher, 4),
                total_fees=round(fees, 4),
                actual_shipping_fee_charged=round(actual_ship, 4),
                expected_payout=expected,
                net_payout_amount=round(net_payout, 4),
                variance=variance,
            )
        )
    out.sort(key=lambda row: abs(row.variance), reverse=True)
    return out[:limit]


@router.get("/margins/export.csv")
def export_csv(
    filters: MarginFilters = Depends(),
    exceptions_only: bool = False,
    session: Session = Depends(get_session),
):
    """CSV export encoded as UTF-8 with BOM so Thai text opens correctly in Excel."""
    conds = filters.conditions(default_statuses=EXCEPTION_STATUSES if exceptions_only else None)
    rows = [
        _as_row(m).model_dump(mode="json")
        for m in session.scalars(select(M).where(*conds).order_by(M.order_date, M.channel_order_id))
    ]
    df = (
        pl.DataFrame(rows, schema=list(MarginRow.model_fields), orient="row")
        if rows
        else pl.DataFrame(schema=list(MarginRow.model_fields))
    )
    buf = io.StringIO()
    df.write_csv(buf)
    body = buf.getvalue().encode("utf-8-sig")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sku_margins.csv"'},
    )
