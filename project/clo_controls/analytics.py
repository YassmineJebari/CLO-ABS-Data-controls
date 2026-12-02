"""Shared analytics: run context, ISIN-level price table, upcoming cashflows, aggregates.

Everything is a pure function of (inputs, config, valuation date): no ``today()``,
no hidden state, so a run is reproducible and testable.
"""
from __future__ import annotations

from functools import cached_property

import numpy as np
import pandas as pd

from .utils import is_valid_isin

POSITION_KEY = ["ValuationDate", "Portfolio", "ISIN"]
CASHFLOW_KEY = ["Portfolio", "ISIN", "CashflowDate", "CashflowType", "Amount"]

STATUS_OK = "OK"
STATUS_BREACH = "Breach"
STATUS_NEW = "New security - no history"
STATUS_PREV_INVALID = "Previous price invalid"
STATUS_CUR_INVALID = "Current price invalid"
STATUS_CONFLICT = "Conflicting current prices"


class Context:
    """Immutable-by-convention bundle handed to every rule."""

    def __init__(self, positions, prices, cashflows, cfg, valuation_date):
        self.positions = positions
        self.prices = prices
        self.cashflows = cashflows
        self.cfg = cfg
        self.valuation_date = pd.Timestamp(valuation_date)

    def severity(self, rule_id: str) -> str:
        return self.cfg["rules"][rule_id]["severity"]

    @cached_property
    def isin_valid(self) -> pd.Series:
        return self.positions["ISIN"].map(is_valid_isin)

    @cached_property
    def position_duplicate_extra(self) -> pd.Series:
        """True for the 2nd, 3rd... occurrence of a (ValuationDate, Portfolio, ISIN) key.
        Rows without ISIN are never treated as duplicates of each other."""
        return self.positions["ISIN"].notna() & self.positions.duplicated(POSITION_KEY, keep="first")

    @cached_property
    def positions_dedup(self) -> pd.DataFrame:
        return self.positions[~self.position_duplicate_extra]

    @cached_property
    def security_lookup(self) -> pd.DataFrame:
        p = self.positions[self.positions["ISIN"].notna()]
        return p.drop_duplicates("ISIN", keep="first").set_index("ISIN")[["SecurityName", "AssetType", "Currency"]]

    @cached_property
    def price_table(self) -> pd.DataFrame:
        return build_price_table(self)


def build_price_table(ctx: Context) -> pd.DataFrame:
    """One row per distinct valid ISIN held, with exactly one control status (precedence below)."""
    pm = ctx.cfg["price_movement"]
    pos = ctx.positions_dedup[ctx.isin_valid.loc[ctx.positions_dedup.index]]
    cols = ["ISIN", "SecurityName", "AssetType", "Currency", "Portfolios", "TotalNominal", "CurrentPrice",
            "PreviousPrice", "PreviousDate", "PriceSource", "AbsChange", "PctChange", "ThresholdPct",
            "Status", "Severity", "MarketValue", "MarketValueImpact", "SourceRow", "PrevSourceRow"]
    if pos.empty:
        return pd.DataFrame(columns=cols)

    t = pos.groupby("ISIN").agg(
        SecurityName=("SecurityName", "first"), AssetType=("AssetType", "first"),
        Currency=("Currency", "first"), SourceRow=("SourceRow", "min"),
        Portfolios=("Portfolio", lambda s: ", ".join(sorted(s.dropna().unique()))),
    )
    t["TotalNominal"] = pos[pos["Nominal"] > 0].groupby("ISIN")["Nominal"].sum().reindex(t.index).fillna(0.0)

    valid_px = pos[pos["MarketPrice"] > 0].groupby("ISIN")["MarketPrice"].agg(["min", "max"]).reindex(t.index)
    conflict = (valid_px["max"] - valid_px["min"]) > 1e-9
    t["CurrentPrice"] = valid_px["min"].where(~conflict)

    prev = (ctx.prices[ctx.prices["ISIN"].notna()]
            .sort_values(["PreviousDate", "SourceRow"], na_position="first")
            .drop_duplicates("ISIN", keep="last")          # latest PreviousDate wins; duplicates flagged by PRC-004
            .set_index("ISIN"))
    t["PreviousPrice"] = prev["PreviousPrice"].reindex(t.index)
    t["PreviousDate"] = prev["PreviousDate"].reindex(t.index)
    t["PriceSource"] = prev["PriceSource"].reindex(t.index)
    t["PrevSourceRow"] = prev["SourceRow"].reindex(t.index)
    has_prev = t.index.isin(prev.index)

    no_current = valid_px["min"].isna()
    prev_invalid = ~(t["PreviousPrice"] > 0)
    t["Status"] = np.select(
        [no_current, conflict, ~has_prev, prev_invalid],       # precedence: first match wins
        [STATUS_CUR_INVALID, STATUS_CONFLICT, STATUS_NEW, STATUS_PREV_INVALID],
        default=STATUS_OK,
    )
    computed = t["Status"] == STATUS_OK
    t["AbsChange"] = np.where(computed, t["CurrentPrice"] - t["PreviousPrice"], np.nan)
    t["PctChange"] = np.where(computed, t["AbsChange"] / t["PreviousPrice"], np.nan)   # prev > 0 guaranteed here

    thr = t["AssetType"].map(pm["thresholds_pct"]).fillna(pm["default_threshold_pct"]) / 100.0
    t["ThresholdPct"] = thr
    mag = t["PctChange"].abs().round(8)                         # rounding makes the "exactly 5.00%" case deterministic
    thr_r = thr.round(8)
    breach = computed & ((mag > thr_r) if pm["strict_inequality"] else (mag >= thr_r))
    critical = breach & (mag >= (thr * pm["escalation_multiple"]).round(8))
    t.loc[breach, "Status"] = STATUS_BREACH
    t["Severity"] = np.where(critical, "Critical", np.where(breach, ctx.severity("PRC-002"), ""))

    t["MarketValue"] = t["TotalNominal"] * t["CurrentPrice"] / 100.0
    t["MarketValueImpact"] = t["TotalNominal"] * t["AbsChange"] / 100.0     # local currency, prices quoted in % of par
    return t.reset_index()[cols]


def build_upcoming_cashflows(ctx: Context) -> pd.DataFrame:
    """Cashflows due in [ValuationDate, ValuationDate + N days] with a configured status.
    Exact duplicates are counted once (they are flagged by CF-002)."""
    cf, cfg = ctx.cashflows, ctx.cfg["cashflows"]
    end = ctx.valuation_date + pd.Timedelta(days=cfg["upcoming_days"])
    extra_dup = cf.duplicated(CASHFLOW_KEY, keep="first")
    mask = ((cf["CashflowDate"] >= ctx.valuation_date) & (cf["CashflowDate"] <= end)
            & cf["Status"].isin(cfg["upcoming_statuses"]) & ~extra_dup)
    d = cf[mask].copy()
    d["SecurityName"] = d["ISIN"].map(ctx.security_lookup["SecurityName"])
    d["AssetType"] = d["ISIN"].map(ctx.security_lookup["AssetType"])
    keys = set(zip(ctx.positions_dedup["Portfolio"], ctx.positions_dedup["ISIN"].dropna()))
    d["HasMatchingPosition"] = [(p, i) in keys for p, i in zip(d["Portfolio"], d["ISIN"])]
    d["DaysToCashflow"] = (d["CashflowDate"] - ctx.valuation_date).dt.days
    cols = ["Portfolio", "ISIN", "SecurityName", "AssetType", "CashflowDate", "DaysToCashflow",
            "CashflowType", "Currency", "Amount", "Status", "HasMatchingPosition", "SourceRow"]
    return d.sort_values(["CashflowDate", "Portfolio", "ISIN"]).reset_index(drop=True)[cols]


def nominal_by_currency(ctx: Context) -> pd.Series:
    """Nominal is never summed across currencies (no FX in scope). Duplicate copies and
    missing/non-positive nominals are excluded; the reconciliation tab shows how many."""
    p = ctx.positions_dedup
    p = p[p["Nominal"] > 0]
    return p.groupby(p["Currency"].fillna("UNKNOWN"))["Nominal"].sum().sort_index()


def resolve_valuation_date(positions: pd.DataFrame, cfg: dict) -> pd.Timestamp:
    override = cfg["general"].get("valuation_date")
    if override:
        return pd.Timestamp(override)
    dates = positions["ValuationDate"].dropna()
    if dates.empty:
        raise ValueError("No valid ValuationDate in positions.xlsx")
    counts = dates.value_counts()
    return pd.Timestamp(counts[counts == counts.max()].index.max())     # mode; latest date breaks ties
