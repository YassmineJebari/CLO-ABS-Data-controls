"""Reproducible synthetic data + anomaly register.

* 100% fictional: issuer names, ISINs (random body + valid Luhn digit) and amounts are invented.
* Fixed seed => same files at every run.
* ``generate(inject=False)`` gives a CLEAN dataset (must produce zero exception).
* ``generate()`` injects documented anomalies. The register is written by the person who injects
  them, from the business definition of each control: it is an ORACLE independent of the engine code.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .utils import isin_check_digit

SEED = 20261128
VAL = pd.Timestamp("2026-11-27")
PREV = pd.Timestamp("2026-11-26")
PORTFOLIOS = ["PF-CLO-EUR-01", "PF-CLO-EUR-02", "PF-CLO-USD-01", "PF-ABS-MULTI-01"]

CLO_DEALS = [("Aurora", "EUR"), ("Borealis", "EUR"), ("Cassini", "EUR"), ("Draco", "EUR"), ("Eridani", "EUR"),
             ("Fornax", "EUR"), ("Gemini", "USD"), ("Hydra", "USD"), ("Ibis", "USD"), ("Lyra", "USD"),
             ("Mensa", "GBP"), ("Norma", "GBP")]
CLO_TRANCHES = [("A", "AAA", (99.6, 100.4)), ("B", "AA", (98.8, 100.0)), ("C", "A", (97.5, 99.5)),
                ("D", "BBB", (95.0, 98.5)), ("E", "BB", (90.0, 96.0))]
ABS_DEALS = [("Alba Auto", "EUR"), ("Brenta Consumer", "EUR"), ("Cirrus Auto", "EUR"), ("Delta Leasing", "EUR"),
             ("Ember Cards", "GBP"), ("Fjord Mortgages", "EUR"), ("Garnet Auto", "USD"), ("Haven RMBS", "GBP"),
             ("Indigo Student", "USD"), ("Juno Equipment", "USD"), ("Kestrel Auto", "EUR"), ("Lumen Consumer", "EUR"),
             ("Mistral SME", "EUR"), ("Nimbus Cards", "GBP")]
ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
MARGIN = {"AAA": 0.013, "AA": 0.018, "A": 0.023, "BBB": 0.033, "BB": 0.060}
SOURCES = ["Vendor-A", "Vendor-B", "Broker"]
POS_COLS = ["ValuationDate", "Portfolio", "ISIN", "SecurityName", "AssetType", "Currency", "Nominal",
            "BookPrice", "MarketPrice", "Rating", "MaturityDate"]


@dataclass
class SyntheticData:
    positions: pd.DataFrame
    previous_prices: pd.DataFrame
    cashflows: pd.DataFrame
    register: pd.DataFrame


def _isin(rng, prefix, used):
    while True:
        body = prefix + "".join(str(d) for d in rng.integers(0, 10, 9))
        isin = body + str(isin_check_digit(body))
        if isin not in used:
            used.add(isin)
            return isin


def _date(year, month, day):
    return pd.Timestamp(year=year + (month - 1) // 12, month=(month - 1) % 12 + 1, day=day)


def _status(d):
    return "Paid" if d < VAL else ("Confirmed" if d <= VAL + pd.Timedelta(days=14) else "Forecast")


def _base_positions(rng):
    used, rows, shared = set(), [], []
    for i, (deal, ccy) in enumerate(CLO_DEALS):
        pf = "PF-CLO-USD-01" if ccy == "USD" else ("PF-CLO-EUR-02" if ccy == "GBP" else PORTFOLIOS[i % 2])
        prefix = "US" if ccy == "USD" else "XS"
        for tr, rating, (lo, hi) in CLO_TRANCHES:
            mkt = round(float(rng.uniform(lo, hi)), 3)
            nominal = float(rng.integers(10, 150) * 100_000)
            rows.append([VAL, pf, _isin(rng, prefix, used), f"{deal} CLO {ROMAN[i]} Class {tr}", "CLO Debt", ccy,
                         nominal, round(mkt + float(rng.uniform(-4, 4)), 3), mkt, rating,
                         _date(2034 + int(rng.integers(0, 7)), int(rng.integers(1, 13)), 15)])
            if i < 4 and tr in ("A", "B"):                    # a few securities held in two portfolios
                shared.append(rows[-1][2])
                other = PORTFOLIOS[1 - i % 2]
                rows.append([VAL, other] + rows[-1][2:6] + [float(rng.integers(10, 80) * 100_000)] + rows[-1][7:])
        mkt = round(float(rng.uniform(55, 80)), 3)
        rows.append([VAL, pf, _isin(rng, prefix, used), f"{deal} CLO {ROMAN[i]} Subordinated Notes", "CLO Equity", ccy,
                     float(rng.integers(5, 50) * 100_000), round(mkt + float(rng.uniform(-6, 6)), 3), mkt, "NR",
                     _date(2036 + int(rng.integers(0, 6)), int(rng.integers(1, 13)), 15)])
    for i, (deal, ccy) in enumerate(ABS_DEALS):
        prefix = "US" if ccy == "USD" else "XS"
        for tr, rating, (lo, hi) in (("A", ["AAA", "AA+"][i % 2], (98.5, 100.5)), ("B", ["A", "BBB+"][i % 2], (96.0, 99.5))):
            mkt = round(float(rng.uniform(lo, hi)), 3)
            rows.append([VAL, "PF-ABS-MULTI-01", _isin(rng, prefix, used), f"{deal} 2025-1 Class {tr}", "ABS", ccy,
                         float(rng.integers(10, 120) * 100_000), round(mkt + float(rng.uniform(-4, 4)), 3), mkt, rating,
                         _date(2028 + int(rng.integers(0, 6)), int(rng.integers(1, 13)), 20)])
    return pd.DataFrame(rows, columns=POS_COLS), shared, used


def _base_prices(rng, positions):
    rows = []
    for isin, g in positions.drop_duplicates("ISIN").groupby("ISIN"):
        r = g.iloc[0]
        amp = 0.04 if r.AssetType == "CLO Equity" else 0.01              # far below the 15% / 5% thresholds
        rows.append([isin, PREV, round(float(r.MarketPrice * (1 + rng.uniform(-amp, amp))), 3), SOURCES[int(rng.integers(0, 3))]])
    return pd.DataFrame(rows, columns=["ISIN", "PreviousDate", "PreviousPrice", "PriceSource"])


def _base_cashflows(rng, positions):
    phase, day, rows = {}, {}, []
    for isin in positions["ISIN"].unique():
        phase[isin], day[isin] = int(rng.integers(0, 3)), int(rng.choice([5, 12, 15, 20]))
    for _, r in positions.iterrows():
        rate = {"CLO Equity": 0.12}.get(r.AssetType, 0.02 + MARGIN.get(r.Rating, 0.02))
        if r.AssetType == "ABS":
            rate = 0.035
        kind = "Coupon"
        for k in range(4):                                   # quarterly coupons / distributions
            d = _date(2026, 9 + phase[r.ISIN] + 3 * k, day[r.ISIN])
            rows.append([r.Portfolio, r.ISIN, d, kind, r.Currency, round(r.Nominal * rate / 4, 2), _status(d)])
        if r.AssetType == "ABS" and r.SecurityName.endswith("Class A"):      # monthly amortisation
            for m in range(9, 16):
                d = _date(2026, m, 20)
                rows.append([r.Portfolio, r.ISIN, d, "Principal", r.Currency, round(r.Nominal * 0.012, 2), _status(d)])
        if int(rng.integers(0, 4)) == 0:                     # annual fee: cash OUT => negative amount
            d = pd.Timestamp("2026-12-15")
            rows.append([r.Portfolio, r.ISIN, d, "Fee", r.Currency, -round(r.Nominal * 0.0005, 2), _status(d)])
    return pd.DataFrame(rows, columns=["Portfolio", "ISIN", "CashflowDate", "CashflowType", "Currency", "Amount", "Status"])


def generate(inject: bool = True, seed: int = SEED) -> SyntheticData:
    rng = np.random.default_rng(seed)
    pos, shared, used = _base_positions(rng)
    prc = _base_prices(rng, pos)
    cf = _base_cashflows(rng, pos)
    if not inject:
        return SyntheticData(pos, prc, cf, pd.DataFrame())

    # ---- target pools: single-portfolio ISINs only, each target used ONCE (no overlapping anomalies)
    single = pos[~pos["ISIN"].isin(shared)]
    pools = {t: list(rng.permutation(single[single.AssetType == t].index)) for t in ("CLO Debt", "CLO Equity", "ABS")}
    pick = lambda t: pools[t].pop()                          # noqa: E731
    reg = []

    def case(cid, file, scenario, row, mod, rule, sev, n, why):
        reg.append({"CaseID": cid, "InputFile": file, "Scenario": scenario, "Portfolio": row[0], "ISIN": row[1],
                    "Modification": mod, "ExpectedRuleID": rule, "ExpectedSeverity": sev,
                    "ExpectedExceptions": n, "Rationale": why})

    def ident(i):
        return (pos.at[i, "Portfolio"], pos.at[i, "ISIN"])

    def append_pos(**kw):
        nonlocal pos
        base = dict(ValuationDate=VAL, Portfolio="PF-CLO-EUR-01", ISIN=None, SecurityName="Synthetic Test Note",
                    AssetType="CLO Debt", Currency="EUR", Nominal=2_000_000.0, BookPrice=99.0, MarketPrice=98.5,
                    Rating="A", MaturityDate=pd.Timestamp("2037-04-15"))
        base.update(kw)
        pos = pd.concat([pos, pd.DataFrame([base])], ignore_index=True)
        return len(pos) - 1

    # =============== positions.xlsx
    append_pos(SecurityName="Orion CLO IX Class B")
    case("D01", "positions", "Missing ISIN", ("PF-CLO-EUR-01", ""), "New row with blank ISIN", "POS-001", "Critical", 1,
         "Blank ISIN cannot be linked to prices or cashflows.")
    i = append_pos(ISIN="XS0123", SecurityName="Pegasus CLO II Class C")
    case("D02", "positions", "ISIN too short", ("PF-CLO-EUR-01", "XS0123"), "New row, ISIN of 6 characters", "POS-012", "Critical", 1,
         "ISIN must have 12 characters.")
    body = "XS" + "".join(str(d) for d in rng.integers(0, 10, 9))
    bad = body + str((isin_check_digit(body) + 1) % 10)
    append_pos(ISIN=bad, SecurityName="Quasar CLO III Class D")
    case("D03", "positions", "ISIN with wrong check digit", ("PF-CLO-EUR-01", bad), "New row, valid length, Luhn digit altered",
         "POS-012", "Critical", 1, "12 characters but checksum does not match.")

    i = pick("CLO Debt")
    pos = pd.concat([pos, pos.loc[[i]]], ignore_index=True)
    case("D04", "positions", "Duplicate position", ident(i), "Row copied exactly once", "POS-002", "Critical", 2,
         "Both occurrences are flagged (keep=False); only the first is kept in aggregates.")
    i = pick("CLO Debt"); pos.at[i, "MarketPrice"] = np.nan
    case("D05", "positions", "Missing market price", ident(i), "MarketPrice blanked", "POS-003", "Critical", 1,
         "Security cannot be valued; price movement status = 'Current price invalid' (no second exception).")
    i = pick("CLO Debt"); pos.at[i, "MarketPrice"] = 0.0
    case("D06", "positions", "Zero market price", ident(i), "MarketPrice = 0", "POS-004", "Critical", 1, "Price must be > 0.")
    i = pick("ABS"); pos.at[i, "BookPrice"] = -100.0
    case("D07", "positions", "Negative book price", ident(i), "BookPrice = -100", "POS-004", "Critical", 1,
         "Price must be > 0; POS-010 is not evaluated when a price is invalid.")
    i = pick("CLO Debt"); pos.at[i, "Nominal"] = 0.0
    case("D08", "positions", "Zero nominal", ident(i), "Nominal = 0", "POS-005", "Critical", 1, "Nominal must be > 0.")
    i = pick("ABS"); pos.at[i, "Nominal"] = -500_000.0
    case("D09", "positions", "Negative nominal", ident(i), "Nominal = -500,000", "POS-005", "Critical", 1, "Nominal must be > 0.")
    i = pick("CLO Debt"); pos.at[i, "Rating"] = np.nan
    case("D10", "positions", "Missing rating (rated asset type)", ident(i), "Rating blanked", "POS-006", "Warning", 1,
         "CLO Debt is normally rated.")
    i = pick("CLO Equity"); pos.at[i, "Rating"] = np.nan
    case("D11", "positions", "Missing rating (CLO Equity)", ident(i), "Rating blanked", "POS-006", "Information", 1,
         "Equity tranches are usually unrated: severity downgraded to Information.")
    i = pick("ABS"); pos.at[i, "Rating"] = "Baa2"
    case("D12", "positions", "Rating outside scale (Moody's notation)", ident(i), "Rating = Baa2", "POS-007", "Warning", 1,
         "Configured scale is S&P/Fitch style.")
    i = pick("CLO Debt"); pos.at[i, "MaturityDate"] = pd.Timestamp("2026-10-15")
    case("D13", "positions", "Matured security still held", ident(i), "MaturityDate = 2026-10-15", "POS-008", "Warning", 1,
         "Maturity is before the valuation date (2026-11-27).")
    i = pick("ABS"); pos.at[i, "ValuationDate"] = pd.Timestamp("2026-11-20")
    case("D14", "positions", "Stale ValuationDate", ident(i), "ValuationDate = 2026-11-20", "POS-011", "Warning", 1,
         "Batch valuation date is 2026-11-27 (most frequent date).")
    i = pick("CLO Debt"); pos.at[i, "BookPrice"] = round(pos.at[i, "MarketPrice"] + 25, 3)
    case("D15", "positions", "Large book/market gap", ident(i), "BookPrice = MarketPrice + 25", "POS-010", "Information", 1,
         "Gap of 25 points > 15 points configured.")
    i = pick("CLO Debt"); pos.at[i, "AssetType"] = "CLO Mezz"
    case("D16", "positions", "AssetType outside reference list", ident(i), "AssetType = 'CLO Mezz'", "POS-013", "Warning", 1,
         "Price threshold falls back to the default (5%): the move stays below it, so no price exception.")
    j = pos[(pos.ISIN == shared[0])].index[1]
    pos.at[j, "MarketPrice"] = round(pos.at[j, "MarketPrice"] + 0.75, 3)
    case("D17", "positions", "Same ISIN priced differently in two portfolios", ("*", shared[0]), "Second portfolio price +0.75",
         "POS-009", "Warning", 2, "Both rows are flagged; price movement status = 'Conflicting current prices'.")
    new_isin = _isin(rng, "XS", used)
    k = append_pos(ISIN=new_isin, SecurityName="Vega CLO IV Class A", Rating="AAA", MarketPrice=99.2, BookPrice=99.5)
    case("D18", "positions", "New security without price history", ("PF-CLO-EUR-01", new_isin),
         "New row; ISIN absent from previous_prices", "PRC-001", "Information", 1, "No previous price to compare with.")
    cf = pd.concat([cf, pd.DataFrame([["PF-CLO-EUR-01", new_isin, pd.Timestamp("2026-12-10"), "Coupon", "EUR", 12_500.00, "Confirmed"]],
                                     columns=cf.columns)], ignore_index=True)

    # =============== price moves (current + previous set explicitly with exact decimals)
    def move(t, cur, prev, cid, scenario, rule, sev, n, why):
        i = pick(t)
        pos.at[i, "MarketPrice"], pos.at[i, "BookPrice"] = cur, cur + 1.0
        prc.loc[prc.ISIN == pos.at[i, "ISIN"], "PreviousPrice"] = prev
        case(cid, "positions + previous_prices", scenario, ident(i), f"Market {cur} vs previous {prev}", rule, sev, n, why)

    move("CLO Debt", 95.0, 100.0, "D19", "CLO Debt move exactly -5.00% (boundary)", "-", "-", 0, "Rule is strict (> 5%): exactly 5% is NOT a breach.")
    move("CLO Debt", 93.5, 100.0, "D20", "CLO Debt move -6.50%", "PRC-002", "Warning", 1, "6.5% > 5% and < 10% (2x threshold).")
    move("ABS", 100.13, 95.0, "D21", "ABS move +5.40%", "PRC-002", "Warning", 1, "5.4% > 5% and < 10%.")
    move("CLO Equity", 78.4, 70.0, "D22", "CLO Equity move +12.00%", "-", "-", 0, "12% < 15% equity threshold (the same move on debt would breach).")
    move("CLO Equity", 60.0, 73.0, "D23", "CLO Equity move -17.81%", "PRC-002", "Warning", 1, "17.8% > 15% and < 30%.")
    move("CLO Debt", 88.0, 100.0, "D24", "CLO Debt move -12.00%", "PRC-002", "Critical", 1, "12% >= 2 x 5% => escalated to Critical.")

    # =============== previous_prices.xlsx
    i = pick("CLO Debt"); prc.loc[prc.ISIN == pos.at[i, "ISIN"], "PreviousPrice"] = 0.0
    case("D25", "previous_prices", "Previous price = 0", ident(i), "PreviousPrice = 0", "PRC-003", "Warning", 1, "Division by zero must be avoided, not crash.")
    i = pick("CLO Debt"); prc.loc[prc.ISIN == pos.at[i, "ISIN"], "PreviousPrice"] = np.nan
    case("D26", "previous_prices", "Previous price blank", ident(i), "PreviousPrice blanked", "PRC-003", "Warning", 1, "Reference price missing.")
    i = pick("CLO Debt"); src = prc[prc.ISIN == pos.at[i, "ISIN"]].iloc[0]
    prc = pd.concat([prc, pd.DataFrame([[src.ISIN, pd.Timestamp("2026-11-19"), round(src.PreviousPrice * 1.01, 3), "Broker"]],
                                       columns=prc.columns)], ignore_index=True)
    case("D27", "previous_prices", "Duplicate ISIN in previous prices", ("", src.ISIN), "Extra row dated 2026-11-19",
         "PRC-004", "Warning", 2, "Both rows flagged; the latest date (2026-11-26) is used so no price exception.")

    # =============== cashflows.xlsx
    far = cf[(cf.Status == "Forecast") & (cf.CashflowDate > VAL + pd.Timedelta(days=30))].index.tolist()
    far = [x for x in rng.permutation(far)]
    paid = [x for x in rng.permutation(cf[cf.Status == "Paid"].index)]
    cid_ = lambda r: (cf.at[r, "Portfolio"], cf.at[r, "ISIN"])      # noqa: E731
    r = far.pop(); orphan_isin = pos[(pos.Portfolio == "PF-CLO-EUR-01") & (pos.AssetType == "CLO Debt") & ~pos.ISIN.isin(shared)
                                     & pos.ISIN.notna()].iloc[0].ISIN
    cf = pd.concat([cf, pd.DataFrame([["PF-CLO-USD-01", orphan_isin, pd.Timestamp("2027-02-15"), "Coupon", "EUR", 25_000.0, "Forecast"]],
                                     columns=cf.columns)], ignore_index=True)
    case("D28", "cashflows", "Cashflow without matching position", ("PF-CLO-USD-01", orphan_isin), "New row: ISIN not held in that portfolio",
         "CF-001", "Warning", 1, "(Portfolio, ISIN) does not exist in positions.")
    r = far.pop(); cf = pd.concat([cf, cf.loc[[r]]], ignore_index=True)
    case("D29", "cashflows", "Duplicate cashflow", cid_(r), "Row copied exactly once", "CF-002", "Warning", 2, "Both occurrences flagged.")
    r = paid.pop(); cf.at[r, "Status"] = "Forecast"
    case("D30", "cashflows", "Past date but status Forecast", cid_(r), "Status Paid -> Forecast", "CF-003", "Warning", 1,
         f"Date {cf.at[r, 'CashflowDate']:%Y-%m-%d} < 2026-11-27.")
    r = far.pop(); cf.at[r, "Status"] = "Paid"
    case("D31", "cashflows", "Paid cashflow in the future", cid_(r), "Status Forecast -> Paid", "CF-006", "Warning", 1,
         f"Date {cf.at[r, 'CashflowDate']:%Y-%m-%d} > 2026-11-27.")
    r = far.pop(); cf.at[r, "Amount"] = np.nan
    case("D32", "cashflows", "Missing amount", cid_(r), "Amount blanked", "CF-004", "Warning", 1, "Amount required.")
    r = far.pop(); cf.at[r, "Amount"] = 0.0
    case("D33", "cashflows", "Zero amount", cid_(r), "Amount = 0", "CF-004", "Warning", 1, "Amount equal to zero.")
    r = far.pop(); cf.at[r, "CashflowType"] = "Interest"
    case("D34", "cashflows", "Cashflow type outside list", cid_(r), "CashflowType = 'Interest'", "CF-005", "Warning", 1, "Allowed: Coupon, Principal, Fee.")
    r = far.pop(); cf.at[r, "Currency"] = "USD"
    case("D35", "cashflows", "Cashflow currency differs from position", cid_(r), "Currency -> USD (position is not USD)",
         "CF-007", "Warning", 1, "Cash currency must equal the position currency.")

    # ---- boundary cases of the 30-day window (no anomaly expected, checked via the upcoming view)
    clean_keys = [[pos.at[i, "Portfolio"], pos.at[i, "ISIN"], pos.at[i, "Currency"]] for i in (pick("CLO Debt") for _ in range(3))]
    for (pf, isin, ccy), d, amt, bid, txt in zip(clean_keys, ["2026-11-27", "2026-12-27", "2026-12-28"],
                                                 [111_111.11, 222_222.22, 333_333.33], ["B01", "B02", "B03"],
                                                 ["Cashflow on the valuation date (Forecast): IN the 30D window and NOT 'past-dated'",
                                                  "Cashflow exactly 30 days after valuation: IN the window (inclusive bound)",
                                                  "Cashflow 31 days after valuation: OUT of the window"]):
        cf = pd.concat([cf, pd.DataFrame([[pf, isin, pd.Timestamp(d), "Coupon", ccy, amt, "Forecast"]], columns=cf.columns)], ignore_index=True)
        case(bid, "cashflows", txt, (pf, isin), f"New Coupon row dated {d}, amount marker {amt:,.2f}", "-", "-", 0,
             "Boundary test: no exception expected." + (" Excluded from the 30D table." if bid == "B03" else " Included in the 30D table."))

    return SyntheticData(pos[POS_COLS], prc, cf, pd.DataFrame(reg))
