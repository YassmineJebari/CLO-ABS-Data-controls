"""Small, pure helpers (ISIN validation, hashing)."""
from __future__ import annotations

import hashlib
import re

_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def isin_check_digit(body11: str) -> int:
    """Luhn check digit of the first 11 characters of an ISIN (letters -> 10..35)."""
    digits = "".join(str(int(ch, 36)) for ch in body11)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:          # the check digit will sit at the non-doubled position
            d *= 2
        total += d // 10 + d % 10
    return (10 - total % 10) % 10


def isin_problem(isin: object) -> str | None:
    """Return None if the ISIN is valid, otherwise a short human-readable reason."""
    if not isinstance(isin, str) or not isin:
        return "missing"
    if len(isin) != 12:
        return f"length {len(isin)} instead of 12"
    if not _ISIN_RE.match(isin):
        return "format (2 letters + 9 alphanumerics + 1 digit expected)"
    if isin_check_digit(isin[:11]) != int(isin[11]):
        return "checksum (Luhn) mismatch"
    return None


def is_valid_isin(isin: object) -> bool:
    return isin_problem(isin) is None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
