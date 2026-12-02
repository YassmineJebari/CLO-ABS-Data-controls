from io import BytesIO

from openpyxl import load_workbook

from clo_controls.reporting import build_excel_report

REQUIRED_TABS = ["Executive Summary", "Exceptions", "Price Movements", "Cashflows 30D", "Data Quality"]


def test_report_structure_and_usability(result):
    wb = load_workbook(BytesIO(build_excel_report(result)))
    assert wb.sheetnames[:5] == REQUIRED_TABS
    for name in ("Exceptions", "Price Movements", "Data Quality"):
        assert wb[name].auto_filter.ref, f"{name}: no filter"
    assert wb["Exceptions"].freeze_panes == "A2"
    assert wb["Exceptions"].max_row - 1 == len(result.exceptions)


def test_summary_cached_values_equal_engine_values(result):
    wb = load_workbook(BytesIO(build_excel_report(result)), data_only=True)
    ws = wb["Executive Summary"]
    cells = {r[0].value.strip(): r[1].value for r in ws.iter_rows(min_row=1, max_row=25, max_col=2) if r[0].value}
    s = result.summary
    assert cells["Total anomalies"] == s["n_exceptions"]
    for sev, n in s["by_severity"].items():
        assert cells[sev] == n
    assert cells["Price movements above threshold"] == s["n_breaches"]


def test_every_control_appears_in_data_quality_tab(result):
    wb = load_workbook(BytesIO(build_excel_report(result)), data_only=True)
    ids = {r[0].value for r in wb["Data Quality"].iter_rows(min_row=5, max_col=1) if r[0].value and "-" in str(r[0].value)}
    assert ids == set(result.scorecard.RuleID)
