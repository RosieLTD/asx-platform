"""Source registry loader and licence gate (ADR-005)."""
from pathlib import Path

import yaml

REQUIRED_FIELDS = [
    "id", "name", "owner", "access_method",
    "licence_status", "personal_use", "frequency", "url",
]
ALLOWED_LICENCE_STATUS = {"open", "personal_use_only", "verify", "restricted"}
DEFAULT_PATH = Path("config/sources.yaml")


def load_registry(path=DEFAULT_PATH):
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    sources = data.get("sources", []) if data else []
    validate(sources)
    return sources


def validate(sources):
    seen = set()
    for s in sources:
        missing = [k for k in REQUIRED_FIELDS if k not in s]
        if missing:
            raise ValueError(f"Source {s.get('id', '?')} is missing fields: {missing}")
        if s["id"] in seen:
            raise ValueError(f"Duplicate source id: {s['id']}")
        seen.add(s["id"])
        if s["licence_status"] not in ALLOWED_LICENCE_STATUS:
            raise ValueError(
                f"Source {s['id']} has invalid licence_status: {s['licence_status']}"
            )


def get_source(sources, source_id):
    for s in sources:
        if s["id"] == source_id:
            return s
    raise KeyError(f"Unknown source: {source_id}")


def require_ingestible(sources, source_id):
    """Return the source, or raise if it is unknown or restricted."""
    s = get_source(sources, source_id)
    if s["licence_status"] == "restricted" or not s["personal_use"]:
        raise PermissionError(
            f"Source '{source_id}' is restricted in the registry and cannot be ingested."
        )
    return s
