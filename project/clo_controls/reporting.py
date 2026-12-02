"""Excel report (xlsxwriter).

Summary figures that can be derived from the report itself are written as LIVE formulas
(COUNTIF / SUMIFS on the other tabs) together with their Python-computed cached value, so that
(1) the workbook recalculates if the user edits it and (2) it displays correctly in any viewer.
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
import xlsxwriter
from xlsxwriter.utility import xl_col_to_name

from .engine import RunResult
from .rules import RULES

FONT = "Arial"
NAVY, GREY = "#1F3864", "#F2F2F2"
SEV_COLORS = {"Critical": ("#C00000", "#FFFFFF"), "Warning": ("#FFC000", "#000000"), "Information": ("#BDD7EE", "#000000")}


class _Fmt:
    def __init__(self, wb):
        base = {"font_name": FONT, "font_size": 10}
        mk = lambda **kw: wb.add_format({**base, **kw})          # noqa: E731
        self.text, self.wrap = mk(), mk(text_wrap=True, valign="top")
        self.head = mk(bold=True, bg_color=NAVY, font_color="#FFFFFF", border=1, text_wrap=True, valign="vcenter")
        self.title = mk(bold=True, font_size=16, font_color=NAVY)
        self.sub = mk(italic=True, font_color="#595959")
        self.section = mk(bold=True, font_size=11, font_color="#FFFFFF", bg_color=NAVY)
        self.label = mk(bold=True, bg_color=GREY, border=1)
        self.int = mk(num_format="#,##0", border=1)
        self.num = mk(num_format="#,##0.00;[Red]-#,##0.00", border=1)
        self.date = mk(num_format="yyyy-mm-dd", border=1)
        self.price = mk(num_format="0.000", border=1)
        self.pct = mk(num_format="0.00%", border=1)
        self.pct1 = mk(num_format="0.0%", border=1)
        self.cell = mk(border=1)
        self.cellwrap = mk(border=1, text_wrap=True, valign="top")
        self.mono = mk(border=1, font_name="Consolas", font_size=9)
        self.sev = {k: mk(bold=True, bg_color=v[0], font_color=v[1], border=1, align="center") for k, v in SEV_COLORS.items()}
        self.rag = {"Red": mk(bold=True, font_size=12, bg_color="#C00000", font_color="#FFFFFF", align="center", border=1),
                    "Amber": mk(bold=True, font_size=12, bg_color="#FFC000", align="center", border=1),
                    "Green": mk(bold=True, font_size=12, bg_color="#70AD47", font_color="#FFFFFF", align="center", border=1)}
        self.red, self.amber, self.blue, self.green = (wb.add_format({"bg_color": c}) for c in ("#F8CBAD", "#FFE699", "#DDEBF7", "#C6E0B4"))


def _table(ws, df, cols, f, widths, row0=0, fmts=None, autofilter=True):
    """cols: [(header, dataframe_column, format_key)]. Returns (first_data_row, last_data_row)."""
    for j, (h, _, _) in enumerate(cols):
        ws.write(row0, j, h, f.head)
        ws.set_column(j, j, widths.get(h, 14))
    ws.set_row(row0, 30)
    for i, rec in enumerate(df.to_dict("records"), start=row0 + 1):
        for j, (_, c, k) in enumerate(cols):
            v = rec[c]
            fmt = getattr(f, k)
            if v is None or (not isinstance(v, str) and pd.isna(v)):
                ws.write_blank(i, j, None, fmt)
            elif isinstance(v, pd.Timestamp):
                ws.write_datetime(i, j, v.to_pydatetime(), fmt)
            elif k == "sev":
                ws.write(i, j, v, f.sev.get(v, f.cell))
            elif isinstance(v, (bool, np.bool_)):
                ws.write(i, j, "Yes" if v else "No", fmt)
            else:
                ws.write(i, j, v.item() if hasattr(v, "item") else v, fmt)
    last = row0 + len(df)
    ws.freeze_panes(row0 + 1, 0)
    if autofilter and len(df):
        ws.autofilter(row0, 0, last, len(cols) - 1)
    return row0 + 1, last


def build_excel_report(res: RunResult) -> bytes:
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "nan_inf_to_errors": True, "strings_to_formulas": False})
    wb.set_properties({"title": "CLO/ABS Data Controls Report", "subject": f"Valuation date {res.valuation_date:%Y-%m-%d}",
                       "comments": "Generated from SYNTHETIC data. Prototype for case study purposes."})
    f = _Fmt(wb)
    ws_sum = wb.add_worksheet("Executive Summary")          # created first so it is the first tab
    ws_exc = wb.add_worksheet("Exceptions")
    ws_px = wb.add_worksheet("Price Movements")
    ws_cf = wb.add_worksheet("Cashflows 30D")
    ws_dq = wb.add_worksheet("Data Quality")
    ws_rec = wb.add_worksheet("Reconciliation")
    ws_log = wb.add_worksheet("Run Log")
    ws_cat = wb.add_worksheet("Rules Catalogue")

    # ------------------------------------------------------------------ Exceptions
    e = res.exceptions
    exc_cols = [("Exception ID", "ExceptionID", "cell"), ("Severity", "Severity", "sev"), ("Rule ID", "RuleID", "cell"),
                ("Exception Type", "RuleName", "cell"), ("Portfolio", "Portfolio", "cell"), ("ISIN", "ISIN", "cell"),
                ("Security Name", "SecurityName", "cell"), ("Asset Type", "AssetType", "cell"), ("Currency", "Currency", "cell"),
                ("Observed Value", "ObservedValue", "cell"), ("Threshold", "Threshold", "cell"),
                ("Comment", "Comment", "cellwrap"), ("Source File", "SourceFile", "cell"), ("Source Row", "SourceRow", "int")]
    _table(ws_exc, e, exc_cols, f, {"Exception ID": 12, "Severity": 12, "Rule ID": 9, "Exception Type": 36, "Portfolio": 17,
                                    "ISIN": 15, "Security Name": 32, "Asset Type": 12, "Currency": 9, "Observed Value": 34,
                                    "Threshold": 18, "Comment": 70, "Source File": 20, "Source Row": 10})
    sev_col = "B"
    ws_exc.conditional_format(1, 0, max(len(e), 1), 0, {"type": "no_blanks", "format": f.text})
    rule_col = "C"

    # ------------------------------------------------------------------ Price Movements
    px = res.price_movements
    px_cols = [("ISIN", "ISIN", "cell"), ("Security Name", "SecurityName", "cell"), ("Asset Type", "AssetType", "cell"),
               ("Currency", "Currency", "cell"), ("Portfolio(s)", "Portfolios", "cell"), ("Total Nominal", "TotalNominal", "int"),
               ("Current Price", "CurrentPrice", "price"), ("Previous Price", "PreviousPrice", "price"),
               ("Absolute Change", "AbsChange", "price"), ("% Change", "PctChange", "pct"), ("Applicable Threshold", "ThresholdPct", "pct1"),
               ("Control Status", "Status", "cell"), ("Severity", "Severity", "sev"), ("Market Value Impact (local ccy)", "MarketValueImpact", "num"),
               ("Previous Price Date", "PreviousDate", "date"), ("Price Source", "PriceSource", "cell")]
    _table(ws_px, px, px_cols, f, {"ISIN": 15, "Security Name": 32, "Asset Type": 12, "Currency": 9, "Portfolio(s)": 28,
                                   "Total Nominal": 15, "Applicable Threshold": 13, "Control Status": 26, "Severity": 12,
                                   "Market Value Impact (local ccy)": 18, "Previous Price Date": 14, "Price Source": 12})
    n_px = max(len(px), 1)
    ws_px.conditional_format(1, 11, n_px, 11, {"type": "cell", "criteria": "==", "value": '"Breach"', "format": f.red})
    ws_px.conditional_format(1, 11, n_px, 11, {"type": "cell", "criteria": "==", "value": '"OK"', "format": f.green})
    ws_px.conditional_format(1, 11, n_px, 11, {"type": "text", "criteria": "containing", "value": "invalid", "format": f.amber})
    ws_px.conditional_format(1, 11, n_px, 11, {"type": "text", "criteria": "containing", "value": "no history", "format": f.blue})
    ws_px.conditional_format(1, 11, n_px, 11, {"type": "text", "criteria": "containing", "value": "Conflicting", "format": f.amber})
    px_status_col = "L"

    # ------------------------------------------------------------------ Cashflows 30D
    cf = res.upcoming_cashflows
    cf_cols = [("Portfolio", "Portfolio", "cell"), ("ISIN", "ISIN", "cell"), ("Security Name", "SecurityName", "cell"),
               ("Date", "CashflowDate", "date"), ("Days to Cashflow", "DaysToCashflow", "int"), ("Cashflow Type", "CashflowType", "cell"),
               ("Currency", "Currency", "cell"), ("Amount", "Amount", "num"), ("Status", "Status", "cell"),
               ("Matching Position", "HasMatchingPosition", "cell")]
    _table(ws_cf, cf, cf_cols, f, {"Portfolio": 17, "ISIN": 15, "Security Name": 32, "Date": 12, "Days to Cashflow": 11,
                                   "Cashflow Type": 13, "Currency": 9, "Amount": 16, "Status": 12, "Matching Position": 12})
    n_cf = max(len(cf), 1)
    ws_cf.conditional_format(1, 9, n_cf, 9, {"type": "cell", "criteria": "==", "value": '"No"', "format": f.red})
    cf_ccy, cf_amt = "G", "H"

    # ------------------------------------------------------------------ Data Quality (scorecard, formulas)
    sc = res.scorecard
    ws_dq.write(0, 0, "Data Quality scorecard: every control is listed, including those with 0 exception", f.title)
    ws_dq.write(1, 0, "Exception counts are live COUNTIF formulas on the 'Exceptions' tab.", f.sub)
    heads = ["Rule ID", "Control", "Source File", "Tested Population", "Population Size", "Configured Severity", "Status",
             "Exceptions", "Exception Rate"]
    for j, h in enumerate(heads):
        ws_dq.write(3, j, h, f.head)
    for i, r in enumerate(sc.to_dict("records"), start=4):
        xl = i + 1
        ws_dq.write(i, 0, r["RuleID"], f.cell); ws_dq.write(i, 1, r["Control"], f.cell)
        ws_dq.write(i, 2, r["SourceFile"], f.cell); ws_dq.write(i, 3, r["Population"], f.cell)
        ws_dq.write_number(i, 4, r["PopulationSize"], f.int); ws_dq.write(i, 5, r["Severity"], f.cell)
        ws_dq.write(i, 6, r["Status"], f.cell)
        ws_dq.write_formula(i, 7, f"=COUNTIF(Exceptions!${rule_col}:${rule_col},A{xl})", f.int, r["Exceptions"])
        ws_dq.write_formula(i, 8, f"=IF(E{xl}=0,0,H{xl}/E{xl})", f.pct, r["ExceptionRate"])
    last_dq = 4 + len(sc)
    ws_dq.autofilter(3, 0, last_dq - 1, len(heads) - 1)
    ws_dq.freeze_panes(4, 0)
    ws_dq.set_column(0, 0, 9); ws_dq.set_column(1, 1, 46); ws_dq.set_column(2, 2, 20); ws_dq.set_column(3, 8, 15)
    ws_dq.write(last_dq + 1, 6, "Total", f.label)
    ws_dq.write_formula(last_dq + 1, 7, f"=SUM(H5:H{last_dq})", f.int, int(sc["Exceptions"].sum()))
    ws_dq.conditional_format(4, 6, last_dq - 1, 6, {"type": "cell", "criteria": "!=", "value": '"Executed"', "format": f.amber})
    ws_dq.conditional_format(4, 7, last_dq - 1, 7, {"type": "cell", "criteria": ">", "value": 0, "format": f.red})
    ws_dq.write(last_dq + 3, 0, "Reading guide: 'Executed' with 0 exception means the control ran and found nothing. "
                                "'Disabled' or 'ERROR' means the control did NOT protect this run.", f.sub)

    # ------------------------------------------------------------------ Reconciliation
    ws_rec.write(0, 0, "Volume reconciliation: nothing disappears silently", f.title)
    for j, h in enumerate(["Section", "Step", "Count", "Reconciled"]):
        ws_rec.write(2, j, h, f.head)
    for i, r in enumerate(res.reconciliation.to_dict("records"), start=3):
        ws_rec.write(i, 0, r["Section"], f.cell); ws_rec.write(i, 1, r["Step"], f.cell)
        ws_rec.write_number(i, 2, r["Count"], f.int); ws_rec.write(i, 3, r["Reconciled"], f.cell)
    ws_rec.set_column(0, 0, 32); ws_rec.set_column(1, 1, 70); ws_rec.set_column(2, 3, 14)
    ws_rec.conditional_format(3, 3, 3 + len(res.reconciliation), 3, {"type": "cell", "criteria": "==", "value": '"BREAK"', "format": f.red})
    ws_rec.conditional_format(3, 3, 3 + len(res.reconciliation), 3, {"type": "cell", "criteria": "==", "value": '"OK"', "format": f.green})

    # ------------------------------------------------------------------ Executive Summary
    s = res.summary
    ws_sum.hide_gridlines(2)
    ws_sum.set_column(0, 0, 44); ws_sum.set_column(1, 1, 22); ws_sum.set_column(2, 2, 70)
    ws_sum.write(0, 0, "CLO / ABS Data Controls - Executive Summary", f.title)
    ws_sum.write(1, 0, f"Valuation date: {res.valuation_date:%Y-%m-%d}  |  SYNTHETIC DATA - case study prototype", f.sub)
    ws_sum.write(3, 0, "Overall status", f.label)
    ws_sum.write(3, 1, s["rag"].upper(), f.rag[s["rag"]])
    ws_sum.write(3, 2, "Red: at least one Critical exception (or a control failed). Amber: Warnings only. Green: no Critical/Warning.", f.sub)

    r = 5
    ws_sum.merge_range(r, 0, r, 2, "Key indicators", f.section); r += 1
    kpis = [("Positions analysed (rows read)", s["n_positions"], "int", "positions.xlsx, all rows incl. those with anomalies", None),
            ("Distinct securities (valid ISIN)", s["n_securities"], "int", "Securities checked for price movement", f"=COUNTA('Price Movements'!$A:$A)-1"),
            ("Portfolios", s["n_portfolios"], "int", "", None)]
    for lab, val, k, note, formula in kpis:
        ws_sum.write(r, 0, lab, f.label)
        (ws_sum.write_formula(r, 1, formula, getattr(f, k), val) if formula else ws_sum.write_number(r, 1, val, getattr(f, k)))
        ws_sum.write(r, 2, note, f.sub); r += 1
    ws_sum.write(r, 0, "Total anomalies", f.label)
    ws_sum.write_formula(r, 1, f"=COUNTA(Exceptions!$A:$A)-1", f.int, s["n_exceptions"]); ws_sum.write(r, 2, "All rows of the 'Exceptions' tab", f.sub); r += 1
    for sev in ("Critical", "Warning", "Information"):
        ws_sum.write(r, 0, f"   {sev}", f.sev[sev])
        ws_sum.write_formula(r, 1, f'=COUNTIF(Exceptions!${sev_col}:${sev_col},"{sev}")', f.int, s["by_severity"][sev]); r += 1
    ws_sum.write(r, 0, "Position rows with at least one Critical exception", f.label)
    ws_sum.write_number(r, 1, s["positions_with_critical"], f.int); r += 1
    ws_sum.write(r, 0, "Price movements above threshold", f.label)
    ws_sum.write_formula(r, 1, f'=COUNTIF(\'Price Movements\'!${px_status_col}:${px_status_col},"Breach")', f.int, s["n_breaches"]); r += 1
    ws_sum.write(r, 0, "New securities without price history", f.label)
    ws_sum.write_formula(r, 1, f'=COUNTIF(\'Price Movements\'!${px_status_col}:${px_status_col},"New security - no history")', f.int, s["n_new_securities"]); r += 1
    ws_sum.write(r, 0, f"Cashflows due in next {res.config['cashflows']['upcoming_days']} days", f.label)
    ws_sum.write_formula(r, 1, f"=COUNT('Cashflows 30D'!${cf_amt}:${cf_amt})", f.int, s["n_upcoming"]); r += 2

    ws_sum.merge_range(r, 0, r, 2, "Nominal by currency (no FX conversion: never summed across currencies)", f.section); r += 1
    for ccy, v in s["nominal_by_currency"].items():
        ws_sum.write(r, 0, ccy, f.label); ws_sum.write_number(r, 1, v, f.int)
        ws_sum.write(r, 2, "Excludes duplicate copies and missing / zero / negative nominals (see Reconciliation)" if r and ccy == next(iter(s["nominal_by_currency"])) else "", f.sub); r += 1
    r += 1
    ws_sum.merge_range(r, 0, r, 2, f"Expected cashflows, next {res.config['cashflows']['upcoming_days']} days, by currency (net, fees negative)", f.section); r += 1
    for ccy, v in s["upcoming_by_currency"].items():
        ws_sum.write(r, 0, ccy, f.label)
        ws_sum.write_formula(r, 1, f'=SUMIFS(\'Cashflows 30D\'!${cf_amt}:${cf_amt},\'Cashflows 30D\'!${cf_ccy}:${cf_ccy},A{r + 1})', f.num, v); r += 1
    r += 1
    ws_sum.merge_range(r, 0, r, 2, "Top 5 price movements by market-value impact (local currency)", f.section); r += 1
    for j, h in enumerate(["Security (ISIN)", "MV impact", "Move / status"]):
        ws_sum.write(r, j, h, f.head)
    r += 1
    for t in s["top_moves"].to_dict("records"):
        ws_sum.write(r, 0, f"{t['SecurityName']} ({t['ISIN']})", f.cell)
        ws_sum.write_number(r, 1, t["MarketValueImpact"], f.num)
        ws_sum.write(r, 2, f"{t['PctChange']:+.2%} on {t['TotalNominal']:,.0f} {t['Currency']} nominal - {t['Status']}"
                           + (f" ({t['Severity']})" if t["Severity"] else ""), f.cell); r += 1
    r += 1
    ws_sum.merge_range(r, 0, r, 2, "Key messages (generated by deterministic rules, not by AI)", f.section); r += 1
    for m in s["key_messages"]:
        ws_sum.merge_range(r, 0, r, 2, "- " + m, f.cellwrap); ws_sum.set_row(r, 30); r += 1

    # ------------------------------------------------------------------ Run Log (traceability)
    lg = res.run_log
    ws_log.write(0, 0, "Run Log: traceability and reproducibility", f.title)
    items = [("Report generated (UTC)", lg["generated_at_utc"]), ("Valuation date", lg["valuation_date"]),
             ("Tool version", lg["tool_version"]), ("Config version", lg["config_version"]),
             ("Config SHA-256 (effective config incl. UI overrides)", lg["config_sha256"]),
             ("Python / pandas", f"{lg['python']} / {lg['pandas']}")]
    for i, (k, v) in enumerate(items, start=2):
        ws_log.write(i, 0, k, f.label); ws_log.write(i, 1, v, f.mono if "SHA" in k else f.cell)
    r0 = 3 + len(items)
    for j, h in enumerate(["Input file", "SHA-256", "Rows read"]):
        ws_log.write(r0, j, h, f.head)
    for i, (name, d) in enumerate(lg["files"].items(), start=r0 + 1):
        ws_log.write(i, 0, name, f.cell); ws_log.write(i, 1, d["sha256"], f.mono); ws_log.write_number(i, 2, d["rows"], f.int)
    r1 = r0 + len(lg["files"]) + 3
    ws_log.write(r1 - 1, 0, "Thresholds and parameters applied", f.section); ws_log.write(r1 - 1, 1, "", f.section); ws_log.write(r1 - 1, 2, "", f.section)
    cfg = res.config
    params = [(f"Price threshold - {k}", f"{v:g} %") for k, v in cfg["price_movement"]["thresholds_pct"].items()]
    params += [("Price threshold - default (unknown asset type)", f"{cfg['price_movement']['default_threshold_pct']:g} %"),
               ("Breach rule", "move > threshold (strict)" if cfg["price_movement"]["strict_inequality"] else "move >= threshold"),
               ("Escalation to Critical", f"move >= {cfg['price_movement']['escalation_multiple']:g} x threshold"),
               ("Upcoming cashflow window", f"{cfg['cashflows']['upcoming_days']} days after valuation date (inclusive), statuses {cfg['cashflows']['upcoming_statuses']}"),
               ("Book / market price gap", f"{cfg['positions']['book_market_gap_points']:g} points")]
    for i, (k, v) in enumerate(params, start=r1):
        ws_log.write(i, 0, k, f.label); ws_log.write(i, 1, v, f.cell)
    ws_log.set_column(0, 0, 50); ws_log.set_column(1, 1, 95); ws_log.set_column(2, 2, 12)

    # ------------------------------------------------------------------ Rules Catalogue
    for j, h in enumerate(["Rule ID", "Control", "Source File", "Severity", "Enabled", "Business rationale"]):
        ws_cat.write(0, j, h, f.head)
    for i, (rid, spec) in enumerate(RULES.items(), start=1):
        rc = cfg["rules"][rid]
        ws_cat.write(i, 0, rid, f.cell); ws_cat.write(i, 1, spec.name, f.cell); ws_cat.write(i, 2, spec.source_file, f.cell)
        ws_cat.write(i, 3, rc["severity"], f.sev[rc["severity"]]); ws_cat.write(i, 4, "Yes" if rc.get("enabled", True) else "No", f.cell)
        ws_cat.write(i, 5, spec.description, f.cellwrap)
    ws_cat.set_column(0, 0, 9); ws_cat.set_column(1, 1, 46); ws_cat.set_column(2, 2, 20); ws_cat.set_column(3, 4, 12); ws_cat.set_column(5, 5, 110)
    ws_cat.autofilter(0, 0, len(RULES), 5); ws_cat.freeze_panes(1, 0)

    # severity colouring on the Data Quality severity column is textual; nothing else to do
    for w in (ws_sum, ws_exc, ws_px, ws_cf, ws_dq, ws_rec, ws_log, ws_cat):
        w.set_landscape(); w.fit_to_pages(1, 0)
    ws_sum.activate()
    wb.close()
    return buf.getvalue()
