import polars as pl
import streamlit as st

from reconciler_app.ui_common import CHANNELS, api, call, merchant_id, rows_frame

st.title("Products & SKU mapping")

tab_products, tab_mappings, tab_unmapped = st.tabs(["Products (COGS)", "SKU mappings", "Unmapped SKUs"])

with tab_products:
    st.caption(
        "Unit COGS and packaging cost per internal SKU. Add, edit or delete rows and click Save, "
        "or upload a CSV/XLSX."
    )
    products = call(api().get, "/products", merchant_id=merchant_id()) or []
    original_skus = {p["internal_sku"] for p in products}
    base = (
        rows_frame(products).select(
            "internal_sku",
            "product_name",
            pl.col("cogs_amount").cast(pl.Float64),
            pl.col("packaging_cost").cast(pl.Float64),
        )
        if products
        else pl.DataFrame(
            schema={
                "internal_sku": pl.Utf8,
                "product_name": pl.Utf8,
                "cogs_amount": pl.Float64,
                "packaging_cost": pl.Float64,
            }
        )
    )
    edited = st.data_editor(
        base.to_pandas(),
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        column_config={
            "cogs_amount": st.column_config.NumberColumn("COGS (฿)", min_value=0.0, format="%.4f"),
            "packaging_cost": st.column_config.NumberColumn("Packaging (฿)", min_value=0.0, format="%.4f"),
        },
        key="products_editor",
    )
    if st.button("Save products", type="primary"):
        rows = [
            {
                "internal_sku": str(r["internal_sku"]).strip(),
                "product_name": str(r["product_name"]).strip(),
                "cogs_amount": float(r["cogs_amount"]),
                "packaging_cost": float(r.get("packaging_cost") or 0.0),
            }
            for r in edited.to_dict("records")
            if r.get("internal_sku")
            and str(r["internal_sku"]).strip()
            and r.get("product_name")
            and str(r["product_name"]).strip()
            and r.get("cogs_amount") is not None
            and r["cogs_amount"] == r["cogs_amount"]
        ]
        kept_skus = {r["internal_sku"] for r in rows}
        removed_skus = sorted(original_skus - kept_skus)
        ok = True
        for sku in removed_skus:
            if call(api().delete, f"/products/{sku}", merchant_id=merchant_id()) is None:
                ok = False
        if ok and rows:
            ok = call(api().post, "/products", params={"merchant_id": merchant_id()}, json=rows) is not None
        if ok:
            st.success(f"Saved {len(rows)} product(s), deleted {len(removed_skus)}.")
            st.rerun()
    up = st.file_uploader(
        "Bulk upload (columns: SKU, Product Name, COGS, Packaging — Thai headers OK)",
        type=["csv", "xlsx"],
        key="products_upload",
    )
    if up and st.button("Upload products"):
        res = call(
            api().post,
            "/products/upload",
            params={"merchant_id": merchant_id()},
            files={"file": (up.name, up.getvalue())},
        )
        if res:
            st.success(f"Upserted {res['upserted']} products.")

with tab_mappings:
    st.caption(
        "Map each marketplace SKU to an internal SKU. Edit or delete rows and click Save, or bulk upload. "
        "A marketplace SKU identical to an internal SKU is matched automatically."
    )
    mappings = call(api().get, "/sku-mappings", merchant_id=merchant_id()) or []
    original_map_by_key = {(m["channel"], m["channel_sku"]): m["mapping_id"] for m in mappings}
    product_skus = [p["internal_sku"] for p in products]
    map_base = (
        rows_frame(mappings).select("channel", "channel_sku", "internal_sku")
        if mappings
        else pl.DataFrame(schema={"channel": pl.Utf8, "channel_sku": pl.Utf8, "internal_sku": pl.Utf8})
    )
    edited_maps = st.data_editor(
        map_base.to_pandas(),
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        column_config={
            "channel": st.column_config.SelectboxColumn("Channel", options=CHANNELS, required=True),
            "channel_sku": st.column_config.TextColumn("Channel SKU", required=True),
            "internal_sku": (
                st.column_config.SelectboxColumn("Internal SKU", options=product_skus, required=True)
                if product_skus
                else st.column_config.TextColumn("Internal SKU", required=True)
            ),
        },
        key="mappings_editor",
    )
    if st.button("Save mappings", type="primary"):
        map_rows = [
            {
                "channel": str(r["channel"]).strip().upper(),
                "channel_sku": str(r["channel_sku"]).strip(),
                "internal_sku": str(r["internal_sku"]).strip(),
            }
            for r in edited_maps.to_dict("records")
            if r.get("channel")
            and str(r["channel"]).strip()
            and r.get("channel_sku")
            and str(r["channel_sku"]).strip()
            and r.get("internal_sku")
            and str(r["internal_sku"]).strip()
        ]
        kept_keys = {(r["channel"], r["channel_sku"]) for r in map_rows}
        removed_ids = [mid for key, mid in original_map_by_key.items() if key not in kept_keys]
        ok = True
        for mid in removed_ids:
            if call(api().delete, f"/sku-mappings/{mid}", merchant_id=merchant_id()) is None:
                ok = False
        if ok and map_rows:
            ok = (
                call(api().post, "/sku-mappings", params={"merchant_id": merchant_id()}, json=map_rows)
                is not None
            )
        if ok:
            st.success(f"Saved {len(map_rows)} mapping(s), deleted {len(removed_ids)}.")
            st.rerun()
    up = st.file_uploader(
        "Bulk upload (columns: Channel, Channel SKU, Internal SKU)",
        type=["csv", "xlsx"],
        key="mappings_upload",
    )
    if up and st.button("Upload mappings"):
        res = call(
            api().post,
            "/sku-mappings/upload",
            params={"merchant_id": merchant_id()},
            files={"file": (up.name, up.getvalue())},
        )
        if res:
            st.success(f"Upserted {res['upserted']} mappings.")

with tab_unmapped:
    st.caption("Order lines whose SKU matched no product. After mapping them, run reconciliation again.")
    unmapped_rows = call(api().get, "/margins/unmapped-skus", merchant_id=merchant_id()) or []
    if not unmapped_rows:
        st.success("Every reconciled order line is mapped.")
    else:
        unmapped = rows_frame(unmapped_rows).select("channel", "channel_sku", "lines", "revenue")
        st.dataframe(unmapped, hide_index=True, width="stretch")
        with st.form("quick_map"):
            choice = st.selectbox(
                "Marketplace SKU",
                unmapped.select(pl.concat_str("channel", "channel_sku", separator=" · "))
                .to_series()
                .to_list(),
            )
            target = st.selectbox("Internal SKU", product_skus)
            if st.form_submit_button("Save mapping", type="primary") and choice and target:
                channel, channel_sku = choice.split(" · ", 1)
                body = [{"channel": channel, "channel_sku": channel_sku, "internal_sku": target}]
                if call(api().post, "/sku-mappings", params={"merchant_id": merchant_id()}, json=body):
                    st.success(
                        f"Mapped {channel} {channel_sku} → {target}. "
                        "Run reconciliation again to update margins."
                    )

st.caption(f"Supported channels: {', '.join(CHANNELS)}")
