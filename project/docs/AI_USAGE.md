# AI usage note

> **To personalise before sending.** This draft documents what actually happened when the project was built
> with Claude (Anthropic). Replace/extend with your own experience; only claim what you really did and be
> ready to explain every line.

## Tools
Claude (Anthropic) for architecture, code, tests and documentation. Python, pytest, LibreOffice (to recalculate the Excel) for verification.

## Parts built with AI
Architecture and rule catalogue, synthetic-data generator, controls, Excel report, Streamlit app, tests, documentation.
**Human part:** choice of the business rules and severities, the assumptions list, review of every rule, and verification.

## Significant prompts (summary)
1. "Develop everything the case study asks, following good practices" + the case-study text and the internship offer.
2. Constraints given: English UI/code/report; show automation, data governance, reliable controls, traceability, decision support, maintainability, critical use of AI; separate mandatory from optional features; do not over-engineer.
3. Roles: "evaluate the solution as a CLO/ABS portfolio manager, an IT Quant engineer and a Data Quality officer".

## AI output I had to correct or challenge (real cases from this build)
| # | What the AI produced | How it was detected | Fix |
|---|---|---|---|
| 1 | Excel writer (`xlsxwriter`) turns any text beginning with `=` into a formula (e.g. threshold text `= 2026-11-27`, reconciliation step `= rows included...`) → `#VALUE!` | LibreOffice recalculation reported 2 errors | `strings_to_formulas: False`; formulas written explicitly with cached values |
| 2 | Ratings were upper-cased at load, so the exception showed `BAA2` instead of the source value `Baa2` | Manual read of the Exceptions output | Keep source value, compare case-insensitively |
| 3 | PRC-003 pointed to the row of `positions.xlsx` while `SourceFile` said `previous_prices.xlsx` | Cross-checked row 96/34 against the real Excel file | Carry `PrevSourceRow` in the price table |
| 4 | Streamlit filter `cf[(cond if x else True) & ...]` crashes when no filter is selected | Headless `AppTest` | Build a boolean mask |
| 5 | Unit-test helper built two "different" ISINs that were identical (same 11-char body) | 3 failing tests, traced to the data | Distinct bodies + assertion |

Typical AI pitfalls I deliberately checked: `duplicated()` without `keep=False`, `today()` instead of the valuation date, division by a zero previous price, NaN handling, Streamlit state, Excel number formats.

## How reliability was verified
1. **Independent oracle**: the anomaly register (`docs/ANOMALY_REGISTER.xlsx`) is built from the business definition of each rule; the test compares engine output to it per case, rule and severity. A deliberate mutation (`>` → `>=`) makes it fail, which proves it is not blind.
2. **Clean dataset = zero exception** (no false positive by construction).
3. **Boundary cases** documented in the register (exactly 5.00%, valuation date, day 30 / day 31 of the window).
4. **Excel recalculation** with LibreOffice: Python values = spreadsheet formulas.
5. **Reconciliation** tab: volumes close to zero difference.
6. Line-by-line review of each rule and manual recomputation of several price moves.
