"""Small hand-made datasets: one behaviour per test (this is what you can modify live)."""
import copy

import numpy as np
import pandas as pd
import pytest

from clo_controls.config import ConfigError, load_config, validate_config, with_overrides
from clo_controls.ingestion import InputValidationError, load_inputs
from clo_controls.engine import run_pipeline
from clo_controls.utils import isin_check_digit, isin_problem
from tests.conftest import run_frames

VAL = "2026-11-27"
ISIN_A, ISIN_B = "XS000000000", "XS000000001"      # 11-char bodies, distinct


def _fix(isin):                                   # make a syntactically valid ISIN from an 11-char body
    return isin[:11] + str(isin_check_digit(isin[:11]))


A, B = _fix(ISIN_A), _fix(ISIN_B)
assert A != B


def pos(**kw):
    base = dict(ValuationDate=VAL, Portfolio="PF1", ISIN=A, SecurityName="Sec A", AssetType="CLO Debt", Currency="EUR",
                Nominal=1_000_000.0, BookPrice=99.0, MarketPrice=100.0, Rating="AAA", MaturityDate="2035-01-15")
    base.update(kw)
    return base


def prc(isin=A, price=100.0, date="2026-11-26"):
    return dict(ISIN=isin, PreviousDate=date, PreviousPrice=price, PriceSource="Vendor-A")


def cf(**kw):
    base = dict(Portfolio="PF1", ISIN=A, CashflowDate="2026-12-10", CashflowType="Coupon", Currency="EUR", Amount=100.0, Status="Forecast")
    base.update(kw)
    return base


def run(positions, prices=None, cashflows=None, cfg=None):
    prices = prices if prices is not None else [prc()]
    cashflows = cashflows if cashflows is not None else [cf()]
    return run_frames(pd.DataFrame(positions), pd.DataFrame(prices), pd.DataFrame(cashflows), cfg)


def rules_hit(res):
    return sorted(res.exceptions.RuleID.tolist())


def test_isin_known_value():
    assert isin_problem("US0378331005") is None            # a public, real-world ISIN used only as a checksum reference
    assert "checksum" in isin_problem("US0378331006")
    assert "length" in isin_problem("XS123")


def test_clean_minimal_dataset_has_no_exception():
    assert rules_hit(run([pos()])) == []


@pytest.mark.parametrize("move,expected", [(95.0, []), (94.9, ["PRC-002"])])
def test_strict_threshold_5pct_for_debt(move, expected):
    # previous 100 -> current 95.0 is exactly -5.00% : not a breach when the rule is strict (>)
    assert rules_hit(run([pos(MarketPrice=move, BookPrice=move)])) == expected


def test_same_move_is_ok_for_equity_but_breach_for_debt():
    eq = run([pos(AssetType="CLO Equity", MarketPrice=88.0, BookPrice=88.0, Rating="NR")])        # -12% vs 15% threshold
    debt = run([pos(MarketPrice=88.0, BookPrice=88.0)])                                            # -12% vs 5% threshold
    assert rules_hit(eq) == [] and rules_hit(debt) == ["PRC-002"]
    assert debt.exceptions.Severity.iloc[0] == "Critical"                                         # 12% >= 2 x 5%


def test_previous_price_zero_does_not_crash_and_is_flagged():
    res = run([pos()], prices=[prc(price=0.0)])
    assert rules_hit(res) == ["PRC-003"]
    assert res.price_movements.PctChange.isna().all()


def test_duplicates_flag_every_occurrence():
    res = run([pos(), pos()])
    assert rules_hit(res) == ["POS-002", "POS-002"]
    assert res.summary["nominal_by_currency"] == {"EUR": 1_000_000.0}       # counted once


def test_missing_isin_is_critical_and_not_price_controlled():
    res = run([pos(), pos(ISIN=None)])
    assert "POS-001" in rules_hit(res)
    assert len(res.price_movements) == 1


def test_blank_rating_severity_depends_on_asset_type():
    debt = run([pos(Rating=None)])
    eq = run([pos(AssetType="CLO Equity", Rating=None)])
    assert debt.exceptions.Severity.iloc[0] == "Warning" and eq.exceptions.Severity.iloc[0] == "Information"


def test_new_security_has_no_price_exception_only_information():
    res = run([pos()], prices=[prc(isin=B)])
    assert rules_hit(res) == ["PRC-001"] and res.exceptions.Severity.iloc[0] == "Information"


def test_cashflow_rules():
    res = run([pos()], cashflows=[cf(CashflowDate="2026-11-01", Status="Forecast"),      # CF-003
                                  cf(CashflowDate="2027-01-10", Status="Paid"),            # CF-006
                                  cf(ISIN=B),                                              # CF-001
                                  cf(CashflowDate="2026-11-27")])                          # on valuation date: fine
    assert rules_hit(res) == ["CF-001", "CF-003", "CF-006"]


def test_upcoming_window_is_inclusive_and_excludes_paid():
    res = run([pos()], cashflows=[cf(CashflowDate="2026-12-27", Amount=1.0), cf(CashflowDate="2026-12-28", Amount=2.0),
                                  cf(CashflowDate="2026-12-01", Status="Paid", Amount=3.0)])
    assert res.upcoming_cashflows.Amount.tolist() == [1.0]


def test_threshold_is_driven_by_config_not_code(cfg):
    low = with_overrides(cfg, thresholds_pct={"CLO Debt": 1.0})
    res = run([pos(MarketPrice=98.0, BookPrice=98.0)], cfg=low)               # -2% : OK at 5%, breach at 1%
    assert rules_hit(res) == ["PRC-002"]
    assert rules_hit(run([pos(MarketPrice=98.0, BookPrice=98.0)], cfg=cfg)) == []


def test_non_strict_inequality_flags_exact_threshold(cfg):
    c = copy.deepcopy(cfg); c["price_movement"]["strict_inequality"] = False
    assert rules_hit(run([pos(MarketPrice=95.0, BookPrice=95.0)], cfg=c)) == ["PRC-002"]


def test_disabled_rule_is_reported_as_disabled(cfg):
    c = copy.deepcopy(cfg); c["rules"]["POS-006"]["enabled"] = False
    res = run([pos(Rating=None)], cfg=c)
    assert rules_hit(res) == [] and res.scorecard.set_index("RuleID").loc["POS-006", "Status"] == "Disabled"


def test_a_crashing_rule_is_visible_not_silent(cfg, monkeypatch):
    from clo_controls import rules
    spec = rules.RULES["POS-003"]
    monkeypatch.setitem(rules.RULES, "POS-003", rules.RuleSpec(spec.rule_id, spec.name, spec.source_file, spec.population,
                                                               spec.description, lambda ctx: 1 / 0))
    res = run([pos()])
    assert "POS-003" in res.rule_errors and res.summary["rag"] == "Red"


def test_missing_columns_block_the_run(cfg):
    bad = pd.DataFrame([pos()]).drop(columns=["Rating"])
    li = load_inputs(bad, pd.DataFrame([prc()]), pd.DataFrame([cf()]), cfg)
    assert not li.ok and "Rating" in li.reports["positions"].missing_columns
    with pytest.raises(InputValidationError):
        run_pipeline(li, cfg)


def test_missing_file_blocks_the_run(cfg):
    li = load_inputs(pd.DataFrame([pos()]), None, pd.DataFrame([cf()]), cfg)
    assert not li.ok and "not provided" in li.error_messages()[0]


def test_non_numeric_value_is_reported_not_silently_dropped(cfg):
    li = load_inputs(pd.DataFrame([pos(Nominal="abc")]), pd.DataFrame([prc()]), pd.DataFrame([cf()]), cfg)
    assert any("Nominal" in i for i in li.reports["positions"].coercion_issues)


def test_invalid_config_fails_early(cfg):
    bad = copy.deepcopy(cfg); bad["rules"]["POS-001"]["severity"] = "Blocker"
    with pytest.raises(ConfigError):
        validate_config(bad)
