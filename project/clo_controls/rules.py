"""Business and data-quality controls.

One rule = one small function decorated with ``@rule(...)``. Each returns a DataFrame with the
common exception schema (EXCEPTION_COLUMNS), so adding a control means: write a function,
add its ID to config/rules.yaml. Nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from .analytics import (CASHFLOW_KEY, POSITION_KEY, STATUS_BREACH, STATUS_CUR_INVALID, STATUS_CONFLICT,
                        STATUS_NEW, STATUS_PREV_INVALID, Context)
from .utils import isin_problem

EXCEPTION_COLUMNS = ["RuleID", "RuleName", "Severity", "Portfolio", "ISIN", "SecurityName", "AssetType",
                     "Currency", "ObservedValue", "Threshold", "Comment", "SourceFile", "SourceRow"]


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    name: str
    source_file: str      # file the exception points to (traceability)
    population: str       # what the control is tested on: positions | previous_prices | cashflows | isins
    description: str      # business rationale, shown in the Rules Catalogue
    func: Callable[[Context], pd.DataFrame]


RULES: dict[str, RuleSpec] = {}


def rule(rule_id: str, name: str, source_file: str, population: str, description: str):
    def deco(fn):
        RULES[rule_id] = RuleSpec(rule_id, name, source_file, population, description, fn)
        return fn
    return deco


def _vec(x, n):
    if isinstance(x, str) or x is None or np.isscalar(x):
        return np.full(n, x, dtype=object)
    return np.asarray(list(x), dtype=object)


def _build(ctx: Context, rule_id: str, rows: pd.DataFrame, observed, comment, *, severity=None, threshold=None):
    """Turn offending source rows into exception records with the standard schema."""
    if rows.empty:
        return pd.DataFrame(columns=EXCEPTION_COLUMNS)
    spec, n = RULES[rule_id], len(rows)
    isin = rows["ISIN"].to_numpy(dtype=object) if "ISIN" in rows else np.full(n, np.nan, dtype=object)

    def attr(name):                                   # own value if the source row has it, else lookup by ISIN
        if name in rows:
            return rows[name].to_numpy(dtype=object)
        return pd.Series(isin).map(ctx.security_lookup[name]).to_numpy(dtype=object)

    out = pd.DataFrame({
        "RuleID": rule_id, "RuleName": spec.name,
        "Severity": _vec(ctx.severity(rule_id) if severity is None else severity, n),
        "Portfolio": rows["Portfolio"].to_numpy(dtype=object) if "Portfolio" in rows else np.full(n, np.nan, dtype=object),
        "ISIN": isin, "SecurityName": attr("SecurityName"), "AssetType": attr("AssetType"),
        "Currency": attr("Currency"), "ObservedValue": _vec(observed, n), "Threshold": _vec(threshold, n),
        "Comment": _vec(comment, n), "SourceFile": spec.source_file, "SourceRow": rows["SourceRow"].to_numpy(),
    })
    return out[EXCEPTION_COLUMNS]


def _fmt(v, nd=3):
    return "(blank)" if pd.isna(v) else (f"{v:,.{nd}f}" if isinstance(v, float) else str(v))


# --------------------------------------------------------------------------- positions.xlsx
@rule("POS-001", "Missing ISIN", "positions.xlsx", "positions",
      "A position without ISIN cannot be matched to prices or cashflows: it escapes every downstream control.")
def pos_missing_isin(ctx):
    r = ctx.positions[ctx.positions["ISIN"].isna()]
    return _build(ctx, "POS-001", r, "(blank)",
                  "ISIN is missing: position cannot be linked to prices/cashflows and is excluded from price controls.")


@rule("POS-002", "Duplicate position", "positions.xlsx", "positions",
      "Same ValuationDate + Portfolio + ISIN more than once inflates exposure. All occurrences are flagged; "
      "only the first one is kept in aggregates.")
def pos_duplicate(ctx):
    p = ctx.positions[ctx.positions["ISIN"].notna()]
    dup = p[p.duplicated(POSITION_KEY, keep=False)]               # keep=False: flag ALL occurrences
    n = dup.groupby(POSITION_KEY, dropna=False)["ISIN"].transform("size")
    return _build(ctx, "POS-002", dup, [f"{k} occurrences" for k in n],
                  "Same ValuationDate/Portfolio/ISIN appears several times; only the first row is kept in aggregates.")


@rule("POS-003", "Missing market price", "positions.xlsx", "positions",
      "No market price means no valuation and no price-movement control for the security.")
def pos_missing_market_price(ctx):
    r = ctx.positions[ctx.positions["MarketPrice"].isna()]
    return _build(ctx, "POS-003", r, "(blank)", "MarketPrice is missing: security cannot be valued or price-controlled.")


@rule("POS-004", "Zero or negative price", "positions.xlsx", "positions",
      "Prices are quoted in % of par: a price <= 0 is a data error for a performing tranche.")
def pos_nonpositive_price(ctx):
    p = ctx.positions
    r = p[(p["MarketPrice"] <= 0) | (p["BookPrice"] <= 0)]
    obs = [", ".join(f"{c}={_fmt(row[c])}" for c in ("MarketPrice", "BookPrice") if row[c] <= 0) for _, row in r.iterrows()]
    return _build(ctx, "POS-004", r, obs, "Price is zero or negative; expected a strictly positive price (% of par).", threshold="> 0")


@rule("POS-005", "Missing, zero or negative nominal", "positions.xlsx", "positions",
      "Nominal drives exposure and cashflows; invalid nominals are excluded from aggregates.")
def pos_bad_nominal(ctx):
    p = ctx.positions
    r = p[p["Nominal"].isna() | (p["Nominal"] <= 0)]
    return _build(ctx, "POS-005", r, [_fmt(v, 0) for v in r["Nominal"]],
                  "Nominal is missing, zero or negative; row excluded from nominal totals.", threshold="> 0")


@rule("POS-006", "Missing rating", "positions.xlsx", "positions",
      "Rating drives risk limits and reporting. Blank rating is only Information for tranches usually unrated "
      "(CLO equity), Warning otherwise.")
def pos_missing_rating(ctx):
    p = ctx.positions
    r = p[p["Rating"].isna()]
    unrated = ctx.cfg["positions"]["unrated_expected_asset_types"]
    sev = np.where(r["AssetType"].isin(unrated), "Information", ctx.severity("POS-006"))
    comment = np.where(r["AssetType"].isin(unrated),
                       "Rating is blank; tranche type is usually unrated (use 'NR' to make it explicit).",
                       "Rating is blank for a rated asset type.")
    return _build(ctx, "POS-006", r, "(blank)", comment, severity=sev)


@rule("POS-007", "Rating outside configured scale", "positions.xlsx", "positions",
      "Ratings must belong to the agreed scale (S&P/Fitch style); other notations (e.g. Moody's) need mapping.")
def pos_invalid_rating(ctx):
    scale = set(ctx.cfg["general"]["rating_scale"])
    p = ctx.positions
    r = p[p["Rating"].notna() & ~p["Rating"].str.upper().isin(scale)]
    return _build(ctx, "POS-007", r, r["Rating"], "Rating is not in the configured rating scale (config: general.rating_scale).")


@rule("POS-008", "Matured security still held", "positions.xlsx", "positions",
      "MaturityDate before the valuation date: the security should have been redeemed or removed.")
def pos_matured(ctx):
    p = ctx.positions
    r = p[p["MaturityDate"] < ctx.valuation_date]
    return _build(ctx, "POS-008", r, [d.strftime("%Y-%m-%d") for d in r["MaturityDate"]],
                  "MaturityDate is earlier than the valuation date but the position is still held.",
                  threshold=f"< {ctx.valuation_date:%Y-%m-%d}")


@rule("POS-009", "Inconsistent market price across portfolios", "positions.xlsx", "positions",
      "The same ISIN must carry a single market price on a given date, whatever the portfolio.")
def pos_conflicting_price(ctx):
    d = ctx.positions[ctx.positions["ISIN"].notna() & (ctx.positions["MarketPrice"] > 0)]
    g = d.groupby("ISIN")["MarketPrice"]
    lo, hi = g.transform("min"), g.transform("max")
    bad = (hi - lo) > 1e-9
    obs = [f"{p:.3f} (range {a:.3f}-{b:.3f})" for p, a, b in zip(d["MarketPrice"][bad], lo[bad], hi[bad])]
    return _build(ctx, "POS-009", d[bad], obs, "Same ISIN is priced differently in several portfolios; price movement not computed.")


@rule("POS-010", "Book/market price gap", "positions.xlsx", "positions",
      "A large gap between book and market price is a valuation signal (impairment / stale book price).")
def pos_book_market_gap(ctx):
    thr = ctx.cfg["positions"]["book_market_gap_points"]
    p = ctx.positions
    gap = (p["BookPrice"] - p["MarketPrice"]).abs()
    r = p[(p["BookPrice"] > 0) & (p["MarketPrice"] > 0) & (gap.round(8) > thr)]
    obs = [f"gap={g:.2f} pts (book {b:.2f} / market {m:.2f})" for g, b, m in zip(gap[r.index], r["BookPrice"], r["MarketPrice"])]
    return _build(ctx, "POS-010", r, obs, "Book price and market price differ by more than the configured gap.", threshold=f"> {thr:g} pts")


@rule("POS-011", "ValuationDate differs from batch date", "positions.xlsx", "positions",
      "All positions of a run must share the same valuation date (mixed dates = stale or mis-loaded rows).")
def pos_valuation_date(ctx):
    p = ctx.positions
    r = p[p["ValuationDate"].isna() | (p["ValuationDate"] != ctx.valuation_date)]
    return _build(ctx, "POS-011", r, [_fmt(d.strftime("%Y-%m-%d")) if pd.notna(d) else "(blank)" for d in r["ValuationDate"]],
                  "ValuationDate differs from the batch valuation date.", threshold=f"= {ctx.valuation_date:%Y-%m-%d}")


@rule("POS-012", "Invalid ISIN (format / checksum)", "positions.xlsx", "positions",
      "ISIN must be 12 characters with a valid Luhn check digit; otherwise joins with prices/cashflows silently fail.")
def pos_invalid_isin(ctx):
    p = ctx.positions
    r = p[p["ISIN"].notna() & ~ctx.isin_valid]
    return _build(ctx, "POS-012", r, r["ISIN"], [f"ISIN invalid: {isin_problem(i)}." for i in r["ISIN"]])


@rule("POS-013", "AssetType / Currency outside reference list", "positions.xlsx", "positions",
      "AssetType drives the price threshold; unknown values would silently fall back to the default threshold.")
def pos_reference_data(ctx):
    g, p = ctx.cfg["general"], ctx.positions
    bad_at = ~p["AssetType"].isin(g["asset_types_allowed"])
    bad_ccy = ~p["Currency"].isin(g["currencies_allowed"])
    r = p[bad_at | bad_ccy]
    obs = [" ; ".join(x for x in (f"AssetType={_fmt(a)}" if ba else "", f"Currency={_fmt(c)}" if bc else "") if x)
           for a, c, ba, bc in zip(r["AssetType"], r["Currency"], bad_at[r.index], bad_ccy[r.index])]
    return _build(ctx, "POS-013", r, obs, "Value is not in the allowed reference list (config: general.*_allowed).")


# --------------------------------------------------------------------------- previous_prices.xlsx (+ price table)
def _price_rows(ctx, status):
    t = ctx.price_table
    return t[t["Status"] == status].rename(columns={"Portfolios": "Portfolio"})


@rule("PRC-001", "New security without price history", "positions.xlsx", "isins",
      "Held ISIN absent from previous_prices: no movement can be computed (new issue or missing history).")
def prc_new_security(ctx):
    r = _price_rows(ctx, STATUS_NEW)
    return _build(ctx, "PRC-001", r, "No previous price",
                  "ISIN has a current price but no entry in previous_prices.xlsx (new issue or missing history).")


@rule("PRC-002", "Price movement above threshold", "positions.xlsx", "isins",
      "|current/previous - 1| above the threshold of the asset type (CLO equity is structurally more volatile). "
      "Escalated to Critical at escalation_multiple x threshold.")
def prc_breach(ctx):
    t = ctx.price_table
    r = t[t["Status"] == STATUS_BREACH].rename(columns={"Portfolios": "Portfolio"})
    obs = [f"{p:+.2%} ({a:.3f} -> {b:.3f})" for p, a, b in zip(r["PctChange"], r["PreviousPrice"], r["CurrentPrice"])]
    thr = [f"{'>' if ctx.cfg['price_movement']['strict_inequality'] else '>='} {x:.1%}" for x in r["ThresholdPct"]]
    com = [f"Daily move exceeds the {at} threshold." + (" Escalated: move >= "
           f"{ctx.cfg['price_movement']['escalation_multiple']:g}x threshold." if s == "Critical" else "")
           for at, s in zip(r["AssetType"], r["Severity"])]
    return _build(ctx, "PRC-002", r, obs, com, severity=r["Severity"], threshold=thr)


@rule("PRC-003", "Previous price missing or non-positive", "previous_prices.xlsx", "isins",
      "Percentage change is undefined when the reference price is missing or <= 0 (division-by-zero guard).")
def prc_prev_invalid(ctx):
    r = _price_rows(ctx, STATUS_PREV_INVALID)
    has_row = r["PrevSourceRow"].notna()
    r = r.assign(SourceRow=r["PrevSourceRow"].where(has_row, r["SourceRow"]))   # row of previous_prices.xlsx when it exists
    obs = [_fmt(v) for v in r["PreviousPrice"]]
    return _build(ctx, "PRC-003", r, obs, "Previous price is missing or not strictly positive; movement cannot be computed.", threshold="> 0")


@rule("PRC-004", "Duplicate ISIN in previous prices", "previous_prices.xlsx", "previous_prices",
      "Several previous prices for one ISIN make the comparison ambiguous. Latest PreviousDate is used; all rows are flagged.")
def prc_duplicate(ctx):
    p = ctx.prices[ctx.prices["ISIN"].notna()]
    dup = p[p.duplicated("ISIN", keep=False)]
    n = dup.groupby("ISIN")["ISIN"].transform("size")
    return _build(ctx, "PRC-004", dup, [f"{k} rows" for k in n],
                  "ISIN appears several times in previous_prices.xlsx; the row with the latest PreviousDate is used.")


# --------------------------------------------------------------------------- cashflows.xlsx
def _position_keys(ctx):
    p = ctx.positions_dedup[ctx.positions_dedup["ISIN"].notna()]
    return set(zip(p["Portfolio"], p["ISIN"]))


@rule("CF-001", "Cashflow without matching position", "cashflows.xlsx", "cashflows",
      "Cashflow on a (Portfolio, ISIN) that is not held: orphan, or a position missing from positions.xlsx.")
def cf_orphan(ctx):
    keys, c = _position_keys(ctx), ctx.cashflows
    r = c[[(p, i) not in keys for p, i in zip(c["Portfolio"], c["ISIN"])]]
    return _build(ctx, "CF-001", r, [f"{_fmt(a, 2)} {t}" for a, t in zip(r["Amount"], r["CashflowType"])],
                  "No position found for this Portfolio/ISIN in positions.xlsx.")


@rule("CF-002", "Duplicate cashflow", "cashflows.xlsx", "cashflows",
      "Same Portfolio/ISIN/date/type/amount twice double-counts expected cash. All occurrences flagged; counted once in the 30D view.")
def cf_duplicate(ctx):
    c = ctx.cashflows
    dup = c[c.duplicated(CASHFLOW_KEY, keep=False)]
    n = dup.groupby(CASHFLOW_KEY, dropna=False)["ISIN"].transform("size")
    return _build(ctx, "CF-002", dup, [f"{k} occurrences" for k in n],
                  "Identical cashflow (Portfolio/ISIN/date/type/amount) appears several times.")


@rule("CF-003", "Past-dated cashflow still Forecast", "cashflows.xlsx", "cashflows",
      "Cash expected before the valuation date should be Confirmed or Paid; a stale Forecast hides a settlement break.")
def cf_stale_forecast(ctx):
    c = ctx.cashflows
    r = c[(c["CashflowDate"] < ctx.valuation_date) & (c["Status"] == "Forecast")]
    return _build(ctx, "CF-003", r, [f"{d:%Y-%m-%d} / Forecast" for d in r["CashflowDate"]],
                  "CashflowDate is before the valuation date but status is still Forecast.",
                  threshold=f"date >= {ctx.valuation_date:%Y-%m-%d}")


@rule("CF-004", "Missing or zero cashflow amount", "cashflows.xlsx", "cashflows",
      "A cashflow without amount (or equal to zero) carries no information and breaks cash forecasts.")
def cf_bad_amount(ctx):
    c = ctx.cashflows
    r = c[c["Amount"].isna() | (c["Amount"] == 0)]
    return _build(ctx, "CF-004", r, [_fmt(v, 2) for v in r["Amount"]], "Amount is missing or equal to zero.")


@rule("CF-005", "Cashflow type / status / currency outside reference list", "cashflows.xlsx", "cashflows",
      "Free-text categories break filters and aggregations (e.g. 'Interest' instead of 'Coupon').")
def cf_reference_data(ctx):
    cfg, c = ctx.cfg["cashflows"], ctx.cashflows
    masks = {"CashflowType": ~c["CashflowType"].isin(cfg["types_allowed"]),
             "Status": ~c["Status"].isin(cfg["statuses_allowed"]),
             "Currency": ~c["Currency"].isin(ctx.cfg["general"]["currencies_allowed"])}
    any_bad = masks["CashflowType"] | masks["Status"] | masks["Currency"]
    r = c[any_bad]
    obs = [" ; ".join(f"{k}={_fmt(c.at[i, k])}" for k, m in masks.items() if m[i]) for i in r.index]
    return _build(ctx, "CF-005", r, obs, "Value is not in the allowed reference list (config: cashflows.* / general.currencies_allowed).")


@rule("CF-006", "Paid cashflow dated in the future", "cashflows.xlsx", "cashflows",
      "A cashflow cannot already be Paid if its date is after the valuation date.")
def cf_paid_future(ctx):
    c = ctx.cashflows
    r = c[(c["Status"] == "Paid") & (c["CashflowDate"] > ctx.valuation_date)]
    return _build(ctx, "CF-006", r, [f"{d:%Y-%m-%d} / Paid" for d in r["CashflowDate"]],
                  "Status is Paid but CashflowDate is after the valuation date.", threshold=f"date <= {ctx.valuation_date:%Y-%m-%d}")


@rule("CF-007", "Cashflow currency differs from position currency", "cashflows.xlsx", "cashflows",
      "Cash in a currency other than the security's would corrupt currency-level liquidity forecasts.")
def cf_currency_mismatch(ctx):
    p = ctx.positions_dedup[ctx.positions_dedup["ISIN"].notna()]
    ccy = dict(zip(zip(p["Portfolio"], p["ISIN"]), p["Currency"]))
    c = ctx.cashflows
    pos_ccy = pd.Series([ccy.get((a, b)) for a, b in zip(c["Portfolio"], c["ISIN"])], index=c.index, dtype=object)
    r = c[pos_ccy.notna() & c["Currency"].notna() & (pos_ccy != c["Currency"])]
    return _build(ctx, "CF-007", r, [f"cashflow {a} vs position {b}" for a, b in zip(r["Currency"], pos_ccy[r.index])],
                  "Cashflow currency differs from the currency of the matching position.")
