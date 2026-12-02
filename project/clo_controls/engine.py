"""Orchestration: run every enabled rule, aggregate, reconcile, summarise, log."""
from __future__ import annotations

import platform
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import __version__
from .analytics import (STATUS_BREACH, Context, build_upcoming_cashflows, nominal_by_currency,
                        resolve_valuation_date)
from .config import SEVERITIES, config_hash
from .ingestion import InputValidationError, LoadedInputs
from .rules import EXCEPTION_COLUMNS, RULES

SEVERITY_ORDER = {s: i for i, s in enumerate(SEVERITIES)}


@dataclass
class RunResult:
    valuation_date: pd.Timestamp
    exceptions: pd.DataFrame
    price_movements: pd.DataFrame
    upcoming_cashflows: pd.DataFrame
    scorecard: pd.DataFrame
    reconciliation: pd.DataFrame
    summary: dict
    run_log: dict
    config: dict
    reports: dict
    rule_errors: dict = field(default_factory=dict)


def run_pipeline(inputs: LoadedInputs, cfg: dict, generated_at: datetime | None = None) -> RunResult:
    if not inputs.ok:
        raise InputValidationError("; ".join(inputs.error_messages()))
    positions, prices, cashflows = inputs.positions, inputs.previous_prices, inputs.cashflows
    val_date = resolve_valuation_date(positions, cfg)
    ctx = Context(positions, prices, cashflows, cfg, val_date)

    frames, rule_errors, status = [], {}, {}
    for rule_id, spec in RULES.items():
        if not cfg["rules"].get(rule_id, {}).get("enabled", True):
            status[rule_id] = "Disabled"
            continue
        try:
            frames.append(spec.func(ctx))
            status[rule_id] = "Executed"
        except Exception as exc:  # noqa: BLE001 - a crashing control must be VISIBLE, never silent
            rule_errors[rule_id] = f"{type(exc).__name__}: {exc}"
            status[rule_id] = "ERROR"

    frames = [f for f in frames if not f.empty]
    exc_df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=EXCEPTION_COLUMNS)
    exc_df["SourceRow"] = exc_df["SourceRow"].astype("Int64")
    exc_df["_sev"] = exc_df["Severity"].map(SEVERITY_ORDER)
    exc_df = (exc_df.sort_values(["_sev", "RuleID", "Portfolio", "ISIN", "SourceRow"], na_position="last")
              .drop(columns="_sev").reset_index(drop=True))
    exc_df.insert(0, "ExceptionID", [f"EXC-{i + 1:04d}" for i in range(len(exc_df))])

    price_df = ctx.price_table.copy()
    price_df["_abs"] = price_df["MarketValueImpact"].abs()
    price_df = (price_df.sort_values(["_abs", "ISIN"], ascending=[False, True], na_position="last")
                .drop(columns="_abs").reset_index(drop=True))
    upcoming = build_upcoming_cashflows(ctx)
    scorecard = _scorecard(ctx, exc_df, status, rule_errors)
    recon = _reconciliation(ctx, upcoming)
    summary = _summary(ctx, exc_df, price_df, upcoming, rule_errors)
    run_log = _run_log(inputs, cfg, val_date, generated_at)
    return RunResult(val_date, exc_df, price_df, upcoming, scorecard, recon, summary, run_log, cfg,
                     inputs.reports, rule_errors)


def _scorecard(ctx, exc_df, status, rule_errors) -> pd.DataFrame:
    pops = {"positions": len(ctx.positions), "previous_prices": len(ctx.prices),
            "cashflows": len(ctx.cashflows), "isins": len(ctx.price_table)}
    counts = exc_df["RuleID"].value_counts()
    rows = []
    for rid, spec in RULES.items():
        n = int(counts.get(rid, 0))
        pop = pops[spec.population]
        rows.append({"RuleID": rid, "Control": spec.name, "SourceFile": spec.source_file,
                     "Population": spec.population, "PopulationSize": pop,
                     "Severity": ctx.cfg["rules"][rid]["severity"] + (" (up to Critical)" if rid == "PRC-002" else ""),
                     "Status": status[rid], "Exceptions": n,
                     "ExceptionRate": (n / pop) if pop else 0.0,
                     "Detail": rule_errors.get(rid, "")})
    return pd.DataFrame(rows)


def _reconciliation(ctx: Context, upcoming: pd.DataFrame) -> pd.DataFrame:
    """Nothing disappears silently: each waterfall must close to zero difference."""
    p, c, t = ctx.positions, ctx.cashflows, ctx.price_table
    n_read = len(p)
    n_dup = int(ctx.position_duplicate_extra.sum())
    bad_nom = int((p.loc[~ctx.position_duplicate_extra, "Nominal"].isna() | (p.loc[~ctx.position_duplicate_extra, "Nominal"] <= 0)).sum())
    n_incl = int(((~ctx.position_duplicate_extra) & (p["Nominal"] > 0)).sum())
    n_no_valid_isin = int((~ctx.positions_dedup["ISIN"].map(lambda s: isinstance(s, str)) | ~ctx.isin_valid.loc[ctx.positions_dedup.index]).sum())
    cf_read, cf_dup = len(c), int(c.duplicated(["Portfolio", "ISIN", "CashflowDate", "CashflowType", "Amount"], keep="first").sum())

    rows = [("A. Positions -> nominal total", "positions.xlsx rows read", n_read, ""),
            ("A. Positions -> nominal total", "less: duplicate copies (not first occurrence)", -n_dup, ""),
            ("A. Positions -> nominal total", "less: missing / zero / negative nominal", -bad_nom, ""),
            ("A. Positions -> nominal total", "= rows included in nominal total", n_incl, "check")]
    expected_a = n_read - n_dup - bad_nom
    rows.append(("A. Positions -> nominal total", "difference (must be 0)", n_incl - expected_a, "diff"))

    n_isin = len(t)
    rows.append(("B. Securities -> price control", "distinct valid ISINs held", n_isin, ""))
    sums = 0
    for st, k in t["Status"].value_counts().items():
        rows.append(("B. Securities -> price control", f"status: {st}", int(k), ""))
        sums += int(k)
    rows.append(("B. Securities -> price control", "difference (must be 0)", n_isin - sums, "diff"))
    rows.append(("B. Securities -> price control", "memo: position rows without valid ISIN (not price-controlled)", n_no_valid_isin, ""))

    rows += [("C. Cashflows -> 30D view", "cashflows.xlsx rows read", cf_read, ""),
             ("C. Cashflows -> 30D view", "less: duplicate copies", -cf_dup, ""),
             ("C. Cashflows -> 30D view", "= distinct cashflows", cf_read - cf_dup, ""),
             ("C. Cashflows -> 30D view", f"of which due in next {ctx.cfg['cashflows']['upcoming_days']} days (configured statuses)", len(upcoming), "")]
    out = pd.DataFrame(rows, columns=["Section", "Step", "Count", "Kind"])
    out["Reconciled"] = np.where(out["Kind"] == "diff", np.where(out["Count"] == 0, "OK", "BREAK"), "")
    return out.drop(columns="Kind")


def _summary(ctx, exc_df, price_df, upcoming, rule_errors) -> dict:
    sev = {s: int((exc_df["Severity"] == s).sum()) for s in SEVERITIES}
    rag = "Red" if sev["Critical"] or rule_errors else ("Amber" if sev["Warning"] else "Green")
    pos_rows = exc_df[(exc_df["SourceFile"] == "positions.xlsx") & (exc_df["Severity"] == "Critical")]["SourceRow"].nunique()
    breaches = price_df[price_df["Status"] == STATUS_BREACH]
    cf_by_ccy = upcoming.groupby("Currency")["Amount"].sum().sort_index()
    top = price_df.dropna(subset=["MarketValueImpact"]).head(5)

    msgs = []
    if rule_errors:
        msgs.append(f"{len(rule_errors)} control(s) failed to run: results are incomplete ({', '.join(rule_errors)}).")
    if sev["Critical"]:
        msgs.append(f"{sev['Critical']} Critical exception(s) on {pos_rows} position row(s) should be corrected before the data is used downstream.")
    if len(breaches):
        crit = int((breaches["Severity"] == "Critical").sum())
        b = breaches.reindex(breaches["MarketValueImpact"].abs().sort_values(ascending=False).index).iloc[0]
        msgs.append(f"{len(breaches)} price movement(s) above threshold ({crit} Critical). Largest market-value impact: "
                    f"{b['SecurityName']} ({b['ISIN']}) {b['PctChange']:+.2%}, {b['MarketValueImpact']:+,.0f} {b['Currency']}.")
    n_new = int((price_df["Status"] == "New security - no history").sum())
    if n_new:
        msgs.append(f"{n_new} new security(ies) without price history: movement control not possible, check with the pricing team.")
    if len(upcoming):
        txt = ", ".join(f"{v:,.0f} {k}" for k, v in cf_by_ccy.items())
        msgs.append(f"{len(upcoming)} cashflow(s) expected in the next {ctx.cfg['cashflows']['upcoming_days']} days (net {txt}).")
    if not msgs:
        msgs.append("No exception detected.")

    return {"valuation_date": ctx.valuation_date, "n_positions": len(ctx.positions),
            "n_securities": len(ctx.price_table), "n_portfolios": int(ctx.positions["Portfolio"].nunique()),
            "nominal_by_currency": nominal_by_currency(ctx).to_dict(), "n_exceptions": len(exc_df),
            "by_severity": sev, "rag": rag, "positions_with_critical": int(pos_rows),
            "n_breaches": len(breaches), "n_new_securities": n_new, "n_upcoming": len(upcoming),
            "upcoming_by_currency": cf_by_ccy.to_dict(), "top_moves": top, "key_messages": msgs}


def _run_log(inputs: LoadedInputs, cfg: dict, val_date, generated_at) -> dict:
    return {"generated_at_utc": (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S"),
            "tool_version": __version__, "config_version": cfg.get("config_version", "n/a"),
            "config_sha256": config_hash(cfg), "valuation_date": val_date.strftime("%Y-%m-%d"),
            "python": platform.python_version(), "pandas": pd.__version__,
            "files": {r.filename: {"sha256": r.sha256, "rows": r.n_rows} for r in inputs.reports.values()}}
