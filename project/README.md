# CLO / ABS Data Controls

Prototype that loads three Excel files, runs data-quality and business controls in Python, and returns the
results in a **Streamlit app** and an **auto-generated Excel report**. Built for the Securitised Credit
(CLO/ABS) case study. **All data is synthetic**; no real or confidential data is used or hosted.

**Live app:** `<paste your Streamlit Community Cloud URL here>`

## Quick start

```bash
pip install -r requirements.txt
streamlit run app.py                    # UI: choose "Synthetic demo data" and click "Run controls"
python scripts/generate_synthetic_data.py   # regenerate inputs + anomaly register (fixed seed)
pip install pytest && pytest            # 31 tests
```

## How it works

```
positions.xlsx ─┐                      ┌─> Streamlit (summary, filters, charts, download)
previous_prices ├─> ingestion ─> rules ─> engine ─┤
cashflows.xlsx ─┘   (schema,   (24 controls,      └─> Excel report (8 tabs, live formulas)
                     typing)     config/rules.yaml)
```

| Module | Role |
|---|---|
| `config/rules.yaml` | All thresholds, allowed lists, severities, required columns. No threshold is hard-coded. |
| `clo_controls/ingestion.py` | Reads Excel, checks required columns, types data, keeps the original Excel row (`SourceRow`), reports every conversion failure. |
| `clo_controls/analytics.py` | ISIN-level price table, 30-day cashflow view, aggregates. Pure functions of (inputs, config, valuation date). |
| `clo_controls/rules.py` | One rule = one function with an ID (`POS-003`...). All return the same exception schema. |
| `clo_controls/engine.py` | Runs rules, builds scorecard, reconciliation, summary, run log. A crashing rule is shown as `ERROR`, never swallowed. |
| `clo_controls/reporting.py` | Excel report. Summary counts are live `COUNTIF/SUMIFS` formulas with cached values. |
| `clo_controls/synthetic.py` | Synthetic data + anomaly register (the independent test oracle). |
| `app.py` | UI only, no business logic. |

**Add a rule:** write a function decorated with `@rule("POS-014", ...)` in `rules.py`, add `POS-014` to `config/rules.yaml`. It then appears in the scorecard, the Excel tabs and the UI.
**Change a threshold:** edit `config/rules.yaml` (or the sidebar for one run).

## Controls

| Group | Controls |
|---|---|
| Positions (13) | missing ISIN, duplicate, missing market price, zero/negative price, missing/zero/negative nominal, missing rating (Warning; Information for CLO Equity), rating outside scale, matured security still held, same ISIN priced differently across portfolios, book/market gap, ValuationDate mismatch, invalid ISIN (length + Luhn checksum), AssetType/Currency outside reference list |
| Prices (4) | new security without history, move above threshold (5% CLO Debt/ABS, 15% CLO Equity; Critical at 2x), previous price missing/non-positive, duplicate ISIN in previous prices |
| Cashflows (7) | no matching position, duplicate, past-dated Forecast, missing/zero amount, type/status/currency outside list, Paid with future date, currency differs from position |

Severity: **Critical** = data unusable or exposure distorted; **Warning** = must be reviewed; **Information** = worth knowing, no action required.
Full catalogue with rationale: Excel tab `Rules Catalogue`, or the "Audit & Rules" tab of the app.

## Key assumptions (ambiguities in the brief)

1. **Reference date = valuation date, not today.** "Next 30 days" and "past-dated" are computed from the `ValuationDate` (most frequent date in positions), so results are reproducible. Window is inclusive on both ends.
2. **Tab "Cashflows 3D"** in the brief is read as a typo for **"Cashflows 30D"**.
3. **Prices are quoted in % of par**: market value = Nominal x Price / 100.
4. **No FX**: nominal and cash are never summed across currencies; shown per currency.
5. **Threshold is strict** (`move > 5%`); exactly 5.00% is not a breach (`strict_inequality` in YAML flips this). Moves are rounded to 8 decimals before comparison.
6. **Duplicates**: every occurrence is flagged (full audit trail), only the first is kept in aggregates and the 30D view.
7. **One exception per control** per row: precedence in the price table is current price invalid > conflicting prices > no history > previous price invalid, so one root cause is not reported twice.
8. **Missing rating on CLO Equity is Information**, because equity tranches are usually unrated (`NR` makes it explicit).
9. **Fees are negative** (cash out); 30D totals are net.
10. **Price movements are per ISIN** (previous prices have no portfolio key).
11. Price-movement ranking uses **market-value impact** (nominal x price change / 100, local currency), so a manager sees what matters first.

## Verification

* `pytest`: 31 tests. The key test runs the engine on the synthetic data and compares to `docs/ANOMALY_REGISTER.xlsx`
  (37 expected exceptions: 11 Critical, 23 Warning, 3 Information, plus boundary cases) per case, per rule and per severity: it detects both misses and false positives. A **clean** dataset must give zero exception.
* Excel formulas were recalculated with LibreOffice: 60 formulas, 0 divergence with the Python values.
* Reconciliation tab: rows read = rows kept + rows excluded, per section (difference must be 0).

## Limitations and next steps

* No FX conversion, no yield/spread/OC-test analytics, no historical trend of exceptions.
* One previous price per ISIN; no business-day calendar; unparseable dates are treated as missing (reported as a warning).
* Missing book price and missing maturity date are not flagged (not in the brief).
* Natural next steps: persist run history (SQLite) to track exceptions over time, SQL source instead of Excel, severity-based email alert, rating-vs-price coherence check, FX-converted exposure, CI pipeline (GitHub Actions running `pytest`).

## Deployment (Streamlit Community Cloud)

Public GitHub repo with this folder, then share.streamlit.io > New app > main file `app.py`. Only synthetic data is in the repo.

## AI usage
See `docs/AI_USAGE.md`.
