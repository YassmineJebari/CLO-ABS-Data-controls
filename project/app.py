"""Streamlit front-end. UI only: every business rule lives in clo_controls/ and config/rules.yaml."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from clo_controls import __version__
from clo_controls.config import load_config, with_overrides
from clo_controls.engine import run_pipeline
from clo_controls.ingestion import FILE_SPECS, InputValidationError, load_inputs
from clo_controls.reporting import build_excel_report
from clo_controls.rules import RULES

ROOT = Path(__file__).parent
DEMO = {k: ROOT / "data" / "synthetic" / v["filename"] for k, v in FILE_SPECS.items()}
SEV_ICON = {"Critical": "🔴", "Warning": "🟠", "Information": "🔵"}

st.set_page_config(page_title="CLO/ABS Data Controls", page_icon="📊", layout="wide")
base_cfg = load_config()

# ------------------------------------------------------------------ sidebar
st.sidebar.title("CLO / ABS Data Controls")
st.sidebar.caption(f"v{__version__} · prototype · synthetic data only")
st.sidebar.header("1. Input files")
mode = st.sidebar.radio("Source", ["Synthetic demo data", "Upload my files"], label_visibility="collapsed")
sources = {}
if mode == "Upload my files":
    for key, spec in FILE_SPECS.items():
        sources[key] = st.sidebar.file_uploader(spec["filename"], type=["xlsx"], key=f"up_{key}")
else:
    sources = {k: p for k, p in DEMO.items()}
    st.sidebar.caption("Built-in synthetic files with deliberately injected anomalies.")
    with st.sidebar.expander("Download the sample input files"):
        for key, p in DEMO.items():
            st.download_button(p.name, p.read_bytes(), file_name=p.name, key=f"dl_{key}",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

st.sidebar.header("2. Parameters")
st.sidebar.caption("Defaults come from config/rules.yaml. Overrides apply to this run only and are logged.")
pm = base_cfg["price_movement"]["thresholds_pct"]
thr = {at: st.sidebar.number_input(f"{at} price threshold (%)", 0.1, 100.0, float(v), 0.5, key=f"thr_{at}")
       for at, v in pm.items()}
days = st.sidebar.number_input("Upcoming cashflow window (days)", 1, 365, int(base_cfg["cashflows"]["upcoming_days"]), 1)
cfg = with_overrides(base_cfg, thresholds_pct=thr, upcoming_days=days)

# ------------------------------------------------------------------ step 1: file check
st.title("CLO / ABS Data Controls")
st.caption("Excel inputs → Python controls → Executive Summary, exceptions, price movements, cashflows and an auditable Excel report.")
st.subheader("Step 1 · Input validation")

inputs = load_inputs(sources["positions"], sources["previous_prices"], sources["cashflows"], cfg)
rows = []
for r in inputs.reports.values():
    rows.append({"File": r.filename, "Provided": "✅" if r.present else "❌",
                 "Required columns": "✅ all present" if r.ok else ("—" if not r.present else f"❌ missing: {', '.join(r.missing_columns) or r.error}"),
                 "Rows": r.n_rows, "Extra columns (ignored)": ", ".join(r.extra_columns) or "—",
                 "Type warnings": "; ".join(r.coercion_issues) or "—"})
st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
if not inputs.ok:
    st.info("Provide the three files with all required columns to enable the controls.")

if st.button("▶ Run controls", type="primary", disabled=not inputs.ok):
    try:
        res = run_pipeline(inputs, cfg)
        st.session_state["res"] = res
        st.session_state["xlsx"] = build_excel_report(res)
    except InputValidationError as exc:
        st.error(str(exc))

res = st.session_state.get("res")
if res is None:
    st.stop()

# ------------------------------------------------------------------ results
s = res.summary
st.subheader(f"Step 2 · Results — valuation date {res.valuation_date:%Y-%m-%d}")
st.download_button("⬇ Download Excel report", st.session_state["xlsx"],
                   file_name=f"CLO_ABS_Data_Controls_{res.valuation_date:%Y%m%d}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
if res.rule_errors:
    st.error(f"{len(res.rule_errors)} control(s) failed to run — results are incomplete: {res.rule_errors}")

t_sum, t_exc, t_px, t_cf, t_dq, t_audit = st.tabs(
    ["Executive Summary", "Exceptions", "Price Movements", "Cashflows", "Data Quality", "Audit & Rules"])

with t_sum:
    {"Red": st.error, "Amber": st.warning, "Green": st.success}[s["rag"]](
        f"Overall status: **{s['rag'].upper()}** — "
        f"{s['by_severity']['Critical']} Critical, {s['by_severity']['Warning']} Warning, {s['by_severity']['Information']} Information")
    c = st.columns(6)
    c[0].metric("Positions analysed", s["n_positions"])
    c[1].metric("Securities", s["n_securities"])
    c[2].metric("Portfolios", s["n_portfolios"])
    c[3].metric("🔴 Critical", s["by_severity"]["Critical"])
    c[4].metric("🟠 Warning", s["by_severity"]["Warning"])
    c[5].metric("🔵 Information", s["by_severity"]["Information"])
    left, right = st.columns(2)
    with left:
        st.markdown("**Key messages**")
        for m in s["key_messages"]:
            st.markdown(f"- {m}")
        st.markdown("**Nominal by currency** (no FX: never summed across currencies)")
        st.dataframe(pd.DataFrame({"Currency": list(s["nominal_by_currency"]), "Nominal": list(s["nominal_by_currency"].values())}),
                     hide_index=True, column_config={"Nominal": st.column_config.NumberColumn(format="%,.0f")})
    with right:
        st.markdown("**Exceptions by rule and severity**")
        if len(res.exceptions):
            chart = res.exceptions.groupby(["RuleID", "Severity"]).size().rename("Exceptions").reset_index()
            st.bar_chart(chart, x="RuleID", y="Exceptions", color="Severity")
        st.markdown("**Top 5 market-value impacts** (local currency)")
        top = s["top_moves"][["ISIN", "SecurityName", "PctChange", "MarketValueImpact", "Currency", "Status"]]
        st.dataframe(top, hide_index=True, column_config={
            "PctChange": st.column_config.NumberColumn("% change", format="percent"),
            "MarketValueImpact": st.column_config.NumberColumn("MV impact", format="%,.0f")})

with t_exc:
    e = res.exceptions
    f1, f2, f3, f4 = st.columns(4)
    sev = f1.multiselect("Severity", list(SEV_ICON), default=list(SEV_ICON))
    pf = f2.multiselect("Portfolio", sorted(e["Portfolio"].dropna().unique()))
    at = f3.multiselect("Asset type", sorted(e["AssetType"].dropna().unique()))
    rl = f4.multiselect("Rule", sorted(e["RuleID"].unique()))
    q = st.text_input("Search (ISIN, security name, comment)")
    v = e[e["Severity"].isin(sev)]
    if pf: v = v[v["Portfolio"].isin(pf)]
    if at: v = v[v["AssetType"].isin(at)]
    if rl: v = v[v["RuleID"].isin(rl)]
    if q:
        blob = v[["ISIN", "SecurityName", "Comment", "ObservedValue"]].fillna("").astype(str).agg(" ".join, axis=1)
        v = v[blob.str.contains(q, case=False, regex=False)]
    st.caption(f"{len(v)} of {len(e)} exceptions shown")
    show = v.copy()
    show.insert(1, "Sev", show["Severity"].map(SEV_ICON))
    st.dataframe(show.drop(columns=["RuleName"]), hide_index=True, use_container_width=True, height=480)

with t_px:
    px = res.price_movements
    only = st.toggle("Show only exceptions (anything not 'OK')", value=False)
    v = px[px["Status"] != "OK"] if only else px
    top = px.dropna(subset=["MarketValueImpact"]).head(15)
    st.markdown("**Largest market-value impacts** (|nominal × price change|, local currency)")
    st.bar_chart(top.set_index("ISIN")["MarketValueImpact"])
    st.dataframe(v, hide_index=True, use_container_width=True, height=420, column_config={
        "PctChange": st.column_config.NumberColumn("% change", format="percent"),
        "ThresholdPct": st.column_config.NumberColumn("Threshold", format="percent"),
        "TotalNominal": st.column_config.NumberColumn(format="%,.0f"),
        "MarketValue": None, "SourceRow": None, "PrevSourceRow": None,
        "MarketValueImpact": st.column_config.NumberColumn("MV impact", format="%,.0f")})

with t_cf:
    cf = res.upcoming_cashflows
    st.markdown(f"**{len(cf)} cashflows** due within {res.config['cashflows']['upcoming_days']} days of the valuation date "
                f"(statuses: {', '.join(res.config['cashflows']['upcoming_statuses'])}).")
    if len(cf):
        wk = cf.assign(Week=cf["CashflowDate"].dt.to_period("W").dt.start_time)
        st.bar_chart(wk.pivot_table(index="Week", columns="Currency", values="Amount", aggfunc="sum").fillna(0))
        g1, g2 = st.columns(2)
        pfs = g1.multiselect("Portfolio ", sorted(cf["Portfolio"].unique()))
        ccy = g2.multiselect("Currency ", sorted(cf["Currency"].unique()))
        mask = pd.Series(True, index=cf.index)
        if pfs: mask &= cf["Portfolio"].isin(pfs)
        if ccy: mask &= cf["Currency"].isin(ccy)
        v = cf[mask]
        st.dataframe(v.drop(columns="SourceRow"), hide_index=True, use_container_width=True, height=400,
                     column_config={"Amount": st.column_config.NumberColumn(format="%,.2f")})

with t_dq:
    st.markdown("**Control scorecard** — every control is listed, including those with 0 exception.")
    st.dataframe(res.scorecard.drop(columns=["Population"]), hide_index=True, use_container_width=True, height=420,
                 column_config={"ExceptionRate": st.column_config.NumberColumn("Exception rate", format="percent")})
    st.markdown("**Volume reconciliation** — nothing disappears silently.")
    st.dataframe(res.reconciliation, hide_index=True, use_container_width=True)
    issues = [f"{r.filename}: {i}" for r in res.reports.values() for i in r.coercion_issues]
    if issues:
        st.warning("Type-conversion warnings: " + " | ".join(issues))

with t_audit:
    lg = res.run_log
    st.markdown("**Run log** (also exported to the Excel 'Run Log' tab)")
    st.json({k: v for k, v in lg.items() if k != "files"})
    st.dataframe(pd.DataFrame([{"File": k, "SHA-256": d["sha256"], "Rows": d["rows"]} for k, d in lg["files"].items()]),
                 hide_index=True, use_container_width=True)
    st.markdown("**Rules catalogue**")
    st.dataframe(pd.DataFrame([{"Rule ID": rid, "Control": sp.name, "Source": sp.source_file,
                                "Severity": res.config["rules"][rid]["severity"], "Rationale": sp.description}
                               for rid, sp in RULES.items()]), hide_index=True, use_container_width=True)
    st.markdown("**Effective configuration**")
    st.json(res.config, expanded=False)
