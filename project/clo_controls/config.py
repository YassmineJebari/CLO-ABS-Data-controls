"""Configuration loading, validation, hashing and run-time overrides."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import yaml

SEVERITIES = ("Critical", "Warning", "Information")
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "rules.yaml"


class ConfigError(ValueError):
    """Raised when rules.yaml is malformed. Fail early, with a clear message."""


def load_config(path: str | Path | None = None) -> dict:
    with open(path or DEFAULT_CONFIG_PATH, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    validate_config(cfg)
    return cfg


def validate_config(cfg: dict) -> None:
    for section in ("general", "price_movement", "positions", "cashflows", "required_columns", "rules"):
        if section not in cfg:
            raise ConfigError(f"Missing config section: '{section}'")
    for rule_id, params in cfg["rules"].items():
        if params.get("severity") not in SEVERITIES:
            raise ConfigError(f"{rule_id}: severity must be one of {SEVERITIES}, got {params.get('severity')!r}")
    pm = cfg["price_movement"]
    for asset_type, thr in {**pm["thresholds_pct"], "default": pm["default_threshold_pct"]}.items():
        if not isinstance(thr, (int, float)) or thr <= 0:
            raise ConfigError(f"price_movement threshold for '{asset_type}' must be a positive number")
    if pm["escalation_multiple"] < 1:
        raise ConfigError("price_movement.escalation_multiple must be >= 1")
    days = cfg["cashflows"]["upcoming_days"]
    if not isinstance(days, int) or days < 1:
        raise ConfigError("cashflows.upcoming_days must be a positive integer")
    for name in ("positions", "previous_prices", "cashflows"):
        if not cfg["required_columns"].get(name):
            raise ConfigError(f"required_columns.{name} is empty")


def config_hash(cfg: dict) -> str:
    """Deterministic SHA-256 of the effective configuration (incl. UI overrides)."""
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()


def with_overrides(cfg: dict, *, thresholds_pct: dict | None = None, upcoming_days: int | None = None) -> dict:
    """Return a validated copy of cfg with run-time overrides (used by the Streamlit sidebar)."""
    new = copy.deepcopy(cfg)
    if thresholds_pct:
        new["price_movement"]["thresholds_pct"].update(thresholds_pct)
    if upcoming_days is not None:
        new["cashflows"]["upcoming_days"] = int(upcoming_days)
    validate_config(new)
    return new
