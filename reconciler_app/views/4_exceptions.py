import math

import polars as pl
import streamlit as st

from reconciler_app.ui_common import api, call, filter_bar, merchant_id, rows_frame, status_label

st.title("Exceptions queue")
st.caption("Order lines that need attention, worst profit first. Times are shown in Bangkok time.")
params = filter_bar("exceptions", with_status=True, with_order_id=True)

tab_exc, tab_payout = st.tabs(["Exception lines", "Payout variance audit"])

with tab_exc:
    page_size = 200
    # Fetch page 1 count first if session page is missing, then clamp to valid bounds.
    prev_page = int(st.session_state.get("exceptions_page", 1))
    res = call(api().get, "/exceptions", **params, limit=page_size, offset=(prev_page - 1) * page_size)
    if res is None:
        st.stop()
    total = res["total"]
    max_page = max(1, math.ceil(total / page_size))
    page = st.number_input(
        f"Page (1–{max_page:,})",
        min_value=1,
        max_value=max_page,
        value=min(prev_page, max_page),
        step=1,
        key="exceptions_page_input",
    )
    if page != prev_page:
        st.session_state["exceptions_page"] = page
        res = call(api().get, "/exceptions", **params, limit=page_size, offset=(page - 1) * page_size)
        if res is None:
            st.stop()

    if not res["rows"]:
        st.success("No exceptions for these filters. 🎉")
    else:
        st.caption(f"{total:,} exception lines")
        df = rows_frame(res["rows"]).with_columns(
            pl.col("reconcile_status").map_elements(status_label, return_dtype=pl.Utf8).alias("status"),
            pl.col("order_date").str.slice(0, 16).str.replace("T", " ").alias("order_date (BKK)"),
        )
        st.dataframe(
            df.select(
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

        export_params = {k: v for k, v in params.items() if v}
        if st.button("Prepare CSV export (Excel-ready, UTF-8 BOM)", key="exceptions_prepare_csv"):
            csv_bytes = call(api().download, "/margins/export.csv", **export_params, exceptions_only=True)
            if csv_bytes is not None:
                st.session_state["exceptions_csv_bytes"] = csv_bytes
        if st.session_state.get("exceptions_csv_bytes"):
            st.download_button(
                "Download CSV (Excel-ready, UTF-8 BOM)",
                data=st.session_state["exceptions_csv_bytes"],
                file_name=f"exceptions_{merchant_id()[:8]}.csv",
                mime="text/csv",
                key="exceptions_download_csv",
            )

with tab_payout:
    st.caption(
        "Compares expected order payout (`gross_revenue + buyer_shipping + voucher_subsidy - fees - "
        "actual_shipping`) against marketplace `net_payout_amount` to surface hidden deductions."
    )
    audit_params = {
        k: params[k]
        for k in ("merchant_id", "channel", "order_id", "date_from", "date_to")
        if params.get(k)
    }
    only_mismatches = st.toggle("Mismatches only (|variance| ≥ ฿0.05)", value=True, key="payout_audit_only")
    audit_rows = call(api().get, "/margins/payout-audit", **audit_params, only_mismatches=only_mismatches)
    if audit_rows is None:
        st.stop()
    if not audit_rows:
        st.success("All settled orders match expected payouts within ฿0.05.")
    else:
        adf = rows_frame(audit_rows).with_columns(
            pl.col("order_date").str.slice(0, 16).str.replace("T", " ").alias("order_date (BKK)"),
        )
        st.caption(f"{adf.height:,} order(s) shown")
        st.dataframe(
            adf.select(
                "channel",
                "channel_order_id",
                "order_date (BKK)",
                "settlement_date",
                "gross_revenue",
                "shipping_fee_paid_by_buyer",
                "voucher_platform_subsidy",
                "total_fees",
                "actual_shipping_fee_charged",
                "expected_payout",
                "net_payout_amount",
                "variance",
            ),
            hide_index=True,
            width="stretch",
        )
