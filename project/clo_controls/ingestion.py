"""Loading and structural validation of the three Excel inputs.

Design rules
------------
* Never mutate the user's file; work on a typed copy.
* Never drop data silently: every coercion failure is counted and reported.
* Every row keeps its original Excel row number (``SourceRow``) for traceability.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .utils import sha256_bytes

FILE_SPECS = {
    "positions": {
        "filename": "positions.xlsx",
        "dates": ["ValuationDate", "MaturityDate"],
        "numbers": ["Nominal", "BookPrice", "MarketPrice"],
        "text": ["Portfolio", "ISIN", "SecurityName", "AssetType", "Currency", "Rating"],
    },
    "previous_prices": {
        "filename": "previous_prices.xlsx",
        "dates": ["PreviousDate"],
        "numbers": ["PreviousPrice"],
        "text": ["ISIN", "PriceSource"],
    },
    "cashflows": {
        "filename": "cashflows.xlsx",
        "dates": ["CashflowDate"],
        "numbers": ["Amount"],
        "text": ["Portfolio", "ISIN", "CashflowType", "Currency", "Status"],
    },
}
UPPERCASE_COLUMNS = {"ISIN", "Currency"}     # Rating kept as typed (traceability); compared case-insensitively


class InputValidationError(Exception):
    """Raised when inputs are missing or structurally invalid (rules cannot run)."""


@dataclass
class FileReport:
    key: str
    filename: str
    present: bool = False
    n_rows: int = 0
    sha256: str = ""
    missing_columns: list[str] = field(default_factory=list)
    extra_columns: list[str] = field(default_factory=list)
    coercion_issues: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.present and not self.missing_columns and not self.error


@dataclass
class LoadedInputs:
    positions: pd.DataFrame | None
    previous_prices: pd.DataFrame | None
    cashflows: pd.DataFrame | None
    reports: dict[str, FileReport]

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.reports.values())

    def error_messages(self) -> list[str]:
        msgs = []
        for r in self.reports.values():
            if not r.present:
                msgs.append(f"{r.filename}: file not provided")
            elif r.error:
                msgs.append(f"{r.filename}: cannot be read ({r.error})")
            elif r.missing_columns:
                msgs.append(f"{r.filename}: missing required columns {r.missing_columns}")
        return msgs


def _to_bytes(src) -> bytes:
    if isinstance(src, (str, Path)):
        return Path(src).read_bytes()
    if hasattr(src, "getvalue"):
        return src.getvalue()
    src.seek(0)
    return src.read()


def _clean_text(series: pd.Series, upper: bool) -> pd.Series:
    def f(v):
        if pd.isna(v):
            return np.nan
        s = str(v).strip()
        if not s:
            return np.nan
        return s.upper() if upper else s
    return series.map(f).astype(object)


def _load_one(key: str, src, required: list[str]) -> tuple[pd.DataFrame | None, FileReport]:
    spec = FILE_SPECS[key]
    report = FileReport(key=key, filename=spec["filename"])
    if src is None:
        return None, report
    report.present = True
    try:
        if isinstance(src, pd.DataFrame):                  # used by unit tests
            raw = src.copy()
            report.sha256 = sha256_bytes(raw.to_csv(index=False).encode())
        else:
            data = _to_bytes(src)
            report.sha256 = sha256_bytes(data)
            raw = pd.read_excel(io.BytesIO(data), engine="openpyxl")
    except Exception as exc:  # noqa: BLE001 - surfaced to the user, not swallowed
        report.error = str(exc)
        return None, report

    raw.columns = [str(c).strip() for c in raw.columns]
    report.missing_columns = [c for c in required if c not in raw.columns]
    report.extra_columns = [c for c in raw.columns if c not in required]
    raw.insert(0, "SourceRow", np.arange(len(raw)) + 2)      # Excel row number (header = row 1)
    data_cols = [c for c in raw.columns if c != "SourceRow"]
    raw = raw.dropna(how="all", subset=data_cols).reset_index(drop=True)   # ignore blank trailing rows
    report.n_rows = len(raw)

    for col in spec["text"]:
        if col in raw.columns:
            raw[col] = _clean_text(raw[col], upper=col in UPPERCASE_COLUMNS)
    for col in spec["dates"]:
        if col in raw.columns:
            before = raw[col].notna()
            raw[col] = pd.to_datetime(raw[col], errors="coerce").dt.normalize()
            bad = int((before & raw[col].isna()).sum())
            if bad:
                report.coercion_issues.append(f"{col}: {bad} value(s) are not valid dates (treated as missing)")
    for col in spec["numbers"]:
        if col in raw.columns:
            before = raw[col].notna()
            raw[col] = pd.to_numeric(raw[col], errors="coerce").astype(float)
            bad = int((before & raw[col].isna()).sum())
            if bad:
                report.coercion_issues.append(f"{col}: {bad} value(s) are not numeric (treated as missing)")
    return raw, report


def load_inputs(positions, previous_prices, cashflows, cfg: dict) -> LoadedInputs:
    """Each argument may be a path, an uploaded file-like object, a DataFrame or None."""
    sources = {"positions": positions, "previous_prices": previous_prices, "cashflows": cashflows}
    frames, reports = {}, {}
    for key, src in sources.items():
        frames[key], reports[key] = _load_one(key, src, cfg["required_columns"][key])
    return LoadedInputs(frames["positions"], frames["previous_prices"], frames["cashflows"], reports)
