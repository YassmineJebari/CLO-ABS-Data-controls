"""Write the three synthetic input files and the anomaly register (reproducible, fixed seed).

Usage:  python scripts/generate_synthetic_data.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from clo_controls.synthetic import VAL, generate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _write(df: pd.DataFrame, path: Path, widths: dict | None = None, sheet="Sheet1") -> None:
    with pd.ExcelWriter(path, engine="xlsxwriter", datetime_format="yyyy-mm-dd", date_format="yyyy-mm-dd") as xw:
        df.to_excel(xw, index=False, sheet_name=sheet)
        ws, wb = xw.sheets[sheet], xw.book
        head = wb.add_format({"bold": True, "bg_color": "#1F3864", "font_color": "#FFFFFF", "font_name": "Arial"})
        for j, col in enumerate(df.columns):
            ws.write(0, j, col, head)
            ws.set_column(j, j, (widths or {}).get(col, max(12, min(45, int(df[col].astype(str).str.len().max() or 10) + 2))))
        ws.freeze_panes(1, 0)
        ws.autofilter(0, 0, len(df), len(df.columns) - 1)


def main() -> None:
    data = generate()
    out = ROOT / "data" / "synthetic"
    out.mkdir(parents=True, exist_ok=True)
    _write(data.positions, out / "positions.xlsx")
    _write(data.previous_prices, out / "previous_prices.xlsx")
    _write(data.cashflows, out / "cashflows.xlsx")

    reg = data.register
    summary = (reg[reg.ExpectedRuleID != "-"].groupby(["ExpectedRuleID", "ExpectedSeverity"], as_index=False)
               .agg(ExpectedExceptions=("ExpectedExceptions", "sum"), Cases=("CaseID", "count")))
    sev_tot = summary.groupby("ExpectedSeverity", as_index=False)["ExpectedExceptions"].sum()
    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    with pd.ExcelWriter(docs / "ANOMALY_REGISTER.xlsx", engine="xlsxwriter") as xw:
        reg.to_excel(xw, index=False, sheet_name="Injected Anomalies")
        summary.to_excel(xw, index=False, sheet_name="Expected by Rule")
        sev_tot.to_excel(xw, index=False, sheet_name="Expected by Severity")
        for name, df in (("Injected Anomalies", reg), ("Expected by Rule", summary), ("Expected by Severity", sev_tot)):
            ws = xw.sheets[name]
            ws.freeze_panes(1, 0)
            ws.autofilter(0, 0, len(df), len(df.columns) - 1)
            for j, c in enumerate(df.columns):
                ws.set_column(j, j, min(60, max(12, int(df[c].astype(str).str.len().max()) + 2)))
    reg.to_csv(docs / "anomaly_register.csv", index=False)
    print(f"Positions: {len(data.positions)} rows | prices: {len(data.previous_prices)} | cashflows: {len(data.cashflows)}")
    print(f"Registered cases: {len(reg)} | expected exceptions: {int(summary.ExpectedExceptions.sum())} "
          f"({sev_tot.set_index('ExpectedSeverity').ExpectedExceptions.to_dict()}) | valuation date {VAL:%Y-%m-%d}")


if __name__ == "__main__":
    main()
