import math

import altair as alt
import polars as pl
import streamlit as st

from reconciler_app.ui_common import (
    LOSS_COLOR,
    PROFIT_COLOR,
    SERIES_COLOR,
    STATUS_META,
    api,
    baht,
    call,
    filter_bar,
    merchant_id,
    rows_frame,
    status_label,
)

st.title("Margins")
params = filter_bar("margins", with_order_id=True)

summary = call(api().get, "/margins/summary", **params)
if not summary:
    st.info("No reconciled data yet. Upload exports and run reconciliation first.")
    st.stop()

s = rows_frame(summary)
revenue = s["gross_revenue"].sum()
profit = s["net_profit"].sum()
fees = s["total_fees"].sum()
gap = s["shipping_gap"].sum()

k = st.columns(5)
k[0].metric("Gross revenue", baht(revenue))
k[1].metric("Net profit", baht(profit))
k[2].metric("Net margin", f"{(profit / revenue * 100) if revenue else 0:.1f}%")
k[3].metric("Platform fees", baht(fees))
k[4].metric("Shipping overcharge", baht(gap))

# Exact SQL-aggregated status tiles & margin histogram (no 5,000-row cap)
analytics = call(api().get, "/margins/analytics", **params) or {
    "total_lines": 0,
    "status_counts": {},
    "margin_histogram": [],
}
counts = analytics.get("status_counts", {})
if analytics.get("total_lines", 0):
    cols = st.columns(len(STATUS_META))
    for col, code in zip(cols, STATUS_META, strict=True):
        col.metric(status_label(code), f"{counts.get(code, 0):,}")

st.subheader("Net profit by SKU and channel")
chart_df = s.with_columns(
    pl.concat_str("internal_sku", "channel", separator=" · ").alias("sku_channel"),
    pl.when(pl.col("net_profit") < 0).then(pl.lit("Loss")).otherwise(pl.lit("Profit")).alias("result"),
).to_pandas()
bars = (
    alt.Chart(chart_df)
    .mark_bar(cornerRadiusEnd=4)
    .encode(
        y=alt.Y(
            "sku_channel:N",
            sort="x",
            title=None,
            scale=alt.Scale(paddingInner=0.3),
            axis=alt.Axis(labelLimit=260),
        ),
        x=alt.X("net_profit:Q", title="Net profit (฿)"),
        color=alt.Color(
            "result:N",
            scale=alt.Scale(domain=["Profit", "Loss"], range=[PROFIT_COLOR, LOSS_COLOR]),
            legend=alt.Legend(title=None, orient="top"),
        ),
        tooltip=[
            alt.Tooltip("internal_sku:N", title="SKU"),
            alt.Tooltip("channel:N", title="Channel"),
            alt.Tooltip("quantity:Q", title="Units"),
            alt.Tooltip("gross_revenue:Q", title="Revenue ฿", format=",.2f"),
            alt.Tooltip("net_profit:Q", title="Net profit ฿", format=",.2f"),
            alt.Tooltip("net_margin_pct:Q", title="Margin %", format=".2f"),
        ],
    )
)
zero = alt.Chart().mark_rule(color="#8a8984", strokeWidth=1).encode(x=alt.datum(0))
st.altair_chart(
    (bars + zero).properties(height=alt.Step(30)).configure_axis(grid=False),
    width="stretch",
)

st.subheader("P&L table")
st.dataframe(
    s.select(
        "channel",
        "internal_sku",
        "quantity",
        "gross_revenue",
        "total_cogs",
        "total_packaging",
        "total_fees",
        "shipping_gap",
        "net_profit",
        "net_margin_pct",
    ),
    hide_index=True,
    width="stretch",
    column_config={
        c: st.column_config.NumberColumn(format="%.2f")
        for c in (
            "gross_revenue",
            "total_cogs",
            "total_packaging",
            "total_fees",
            "shipping_gap",
            "net_profit",
            "net_margin_pct",
        )
    },
)

hist_bins = analytics.get("margin_histogram", [])
if hist_bins:
    st.subheader("Margin distribution (order lines with revenue)")
    hist_df = rows_frame(hist_bins).to_pandas()
    hist = (
        alt.Chart(hist_df)
        .mark_bar(color=SERIES_COLOR, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
        .encode(
            x=alt.X("bin_start:Q", bin=alt.Bin(binned=True, step=10), title="Net margin %"),
            x2="bin_end:Q",
            y=alt.Y("count:Q", title="Order lines"),
            tooltip=[
                alt.Tooltip("bin_start:Q", title="From %", format=".0f"),
                alt.Tooltip("bin_end:Q", title="To %", format=".0f"),
                alt.Tooltip("count:Q", title="Lines"),
            ],
        )
        .properties(height=220)
        .configure_axis(grid=False)
    )
    st.altair_chart(hist, width="stretch")

st.divider()
st.subheader("Order-line detail & export")
total_lines = analytics.get("total_lines", 0)
page_size = 100
max_page = max(1, math.ceil(total_lines / page_size))
c_page, c_export = st.columns([1, 2])
page = c_page.number_input(
    f"Page (1–{max_page:,})", min_value=1, max_value=max_page, value=1, step=1, key="margins_page"
)
export_params = {k: v for k, v in params.items() if v}
if c_export.button("Prepare full CSV export (Excel-ready, UTF-8 BOM)", key="margins_prepare_csv"):
    csv_bytes = call(api().download, "/margins/export.csv", **export_params, exceptions_only=False)
    if csv_bytes is not None:
        st.session_state["margins_csv_bytes"] = csv_bytes
if st.session_state.get("margins_csv_bytes"):
    c_export.download_button(
        "Download full margins CSV",
        data=st.session_state["margins_csv_bytes"],
        file_name=f"margins_{merchant_id()[:8]}.csv",
        mime="text/csv",
        key="margins_download_csv",
    )

detail_res = call(api().get, "/margins", **params, limit=page_size, offset=(page - 1) * page_size)
if detail_res and detail_res.get("rows"):
    st.caption(f"Showing {len(detail_res['rows'])} of {detail_res['total']:,} order lines (Bangkok time)")
    detail_df = rows_frame(detail_res["rows"]).with_columns(
        pl.col("reconcile_status").map_elements(status_label, return_dtype=pl.Utf8).alias("status"),
        pl.col("order_date").str.slice(0, 16).str.replace("T", " ").alias("order_date (BKK)"),
    )
    st.dataframe(
        detail_df.select(
            "status",
            "channel",
            "channel_order_id",
            "internal_sku",
            "order_date (BKK)",
            "settlement_date",
            "quantity",
            "gross_revenue",
            "total_cogs",
            "allocated_commission",
            "allocated_service_fee",
            "allocated_transaction",
            "allocated_shipping_gap",
            "net_profit",
            "net_margin_pct",
        ),
        hide_index=True,
        width="stretch",
    )
