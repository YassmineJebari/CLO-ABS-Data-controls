"""The engine is checked against the anomaly register, which was written independently
of the control code (from the business definition of each rule)."""
import pandas as pd

from clo_controls.synthetic import generate
from tests.conftest import run_frames


def _norm(x):
    return "" if pd.isna(x) else str(x)


def test_clean_dataset_has_zero_exception():
    d = generate(inject=False)
    r = run_frames(d.positions, d.previous_prices, d.cashflows)
    assert r.exceptions.empty, r.exceptions[["RuleID", "ISIN", "ObservedValue"]].head()
    assert not r.rule_errors


def test_every_registered_case_is_detected_with_expected_severity(result, synthetic):
    exc = result.exceptions.copy()
    exc["ISIN"], exc["Portfolio"] = exc["ISIN"].map(_norm), exc["Portfolio"].map(_norm)
    for _, c in synthetic.register[synthetic.register.ExpectedRuleID != "-"].iterrows():
        m = (exc.RuleID == c.ExpectedRuleID) & (exc.ISIN == _norm(c.ISIN))
        if c.Portfolio not in ("*", ""):
            m &= exc.Portfolio == c.Portfolio
        hit = exc[m]
        assert len(hit) == c.ExpectedExceptions, f"{c.CaseID}: expected {c.ExpectedExceptions}, got {len(hit)}"
        assert set(hit.Severity) == {c.ExpectedSeverity}, f"{c.CaseID}: severity {set(hit.Severity)}"


def test_no_unexpected_exception_per_rule(result, synthetic):
    reg = synthetic.register
    expected = reg[reg.ExpectedRuleID != "-"].groupby("ExpectedRuleID").ExpectedExceptions.sum().to_dict()
    got = result.exceptions.RuleID.value_counts().to_dict()
    assert got == expected


def test_no_unexpected_exception_per_severity(result, synthetic):
    reg = synthetic.register
    expected = reg[reg.ExpectedRuleID != "-"].groupby("ExpectedSeverity").ExpectedExceptions.sum().to_dict()
    assert result.summary["by_severity"] == expected


def test_boundary_cases_of_30_day_window(result):
    amounts = set(result.upcoming_cashflows.Amount.round(2))
    assert 111_111.11 in amounts       # on valuation date: included
    assert 222_222.22 in amounts       # day 30: included (inclusive bound)
    assert 333_333.33 not in amounts   # day 31: excluded


def test_upcoming_view_matches_independent_computation(result, synthetic):
    cf = synthetic.cashflows.drop_duplicates()
    cf = cf[(cf.CashflowDate >= "2026-11-27") & (cf.CashflowDate <= "2026-12-27") & cf.Status.isin(["Forecast", "Confirmed"])]
    assert len(result.upcoming_cashflows) == len(cf)
    assert abs(result.upcoming_cashflows.Amount.sum() - cf.Amount.sum()) < 0.01


def test_reconciliation_closes(result):
    diffs = result.reconciliation[result.reconciliation.Step.str.startswith("difference")]
    assert (diffs.Reconciled == "OK").all()
