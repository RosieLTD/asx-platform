"""Release timing (B-008): conservative availability dates and the verified upcoming-release calendar."""
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

DEFAULT_PATH = Path("config/release_calendar.yaml")


def _as_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v))


def load_release_config(path=DEFAULT_PATH):
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    rules = data.get("rules", {})
    for key, rule in rules.items():
        if not isinstance(rule.get("lag_days"), int) or rule["lag_days"] < 0:
            raise ValueError(f"Rule {key} needs a non-negative integer lag_days")
    releases = []
    for r in data.get("verified_releases", []):
        for field in ("dataset", "ref_period", "release", "source", "retrieved"):
            if field not in r:
                raise ValueError(f"Verified release is missing '{field}': {r}")
        releases.append({**r, "release": _as_date(r["release"]), "retrieved": _as_date(r["retrieved"])})
    return {"rules": rules, "verified_releases": sorted(releases, key=lambda r: r["release"])}


def dataset_key(series_id):
    """'ABS:CPI:3.10001.10.50.M' -> 'ABS:CPI'."""
    return ":".join(series_id.split(":")[:2])


def assumed_release(cfg, series_id, period_end):
    """Earliest date the observation can be treated as public, or None if there is no rule for the series."""
    rule = cfg["rules"].get(dataset_key(series_id))
    if rule is None:
        return None
    return period_end + timedelta(days=rule["lag_days"])


def upcoming(cfg, today, days=90):
    """Verified releases from today up to `days` ahead, soonest first."""
    end = today + timedelta(days=days)
    return [r for r in cfg["verified_releases"] if today <= r["release"] <= end]
