#!/usr/bin/env bash
# ASX platform - Phase 0 bootstrap. Run once from the root of your repository.
set -e

if [ ! -d .git ]; then
  echo "ERROR: run this from the root of your repository (the folder that contains .git)."
  exit 1
fi

echo "Creating folders..."
mkdir -p .devcontainer .github/workflows config docs src/asxp tests data

echo "Writing project files..."

cat > pyproject.toml << 'EOF'
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "asxp"
version = "0.1.0"
description = "ASX Economic and Alternative Intelligence Platform"
requires-python = ">=3.10"
dependencies = [
    "duckdb==1.1.3",
    "pyyaml==6.0.2",
]

[project.optional-dependencies]
dev = ["pytest==8.3.4"]

[project.scripts]
asxp = "asxp.cli:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
EOF

cat > .gitignore << 'EOF'
data/
.venv/
__pycache__/
*.pyc
*.egg-info/
.env
.pytest_cache/
*.duckdb
*.duckdb.wal
EOF

cat > .devcontainer/devcontainer.json << 'EOF'
{
  "name": "asx-platform",
  "image": "mcr.microsoft.com/devcontainers/python:3.12",
  "postCreateCommand": "pip install -e '.[dev]'",
  "customizations": {
    "vscode": {
      "extensions": ["ms-python.python"]
    }
  }
}
EOF

cat > .github/workflows/ci.yml << 'EOF'
name: tests

on:
  push:
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -e ".[dev]"
      - run: pytest -q
EOF

cat > config/sources.yaml << 'EOF'
# Source registry: single source of truth for licence and access status (ADR-005).
# licence_status: open | personal_use_only | verify | restricted
# 'restricted' sources are blocked from ingestion by the code.
sources:
  - id: dummy
    name: Dummy test source
    owner: local
    access_method: built-in test data
    licence_status: open
    personal_use: true
    frequency: n/a
    url: "local://dummy"
    notes: Used only to prove the pipeline works end to end.

  - id: abs_data_api
    name: Australian Bureau of Statistics Data API
    owner: ABS
    access_method: SDMX REST API
    licence_status: open
    personal_use: true
    frequency: monthly/quarterly
    url: "https://www.abs.gov.au"
    notes: Generally Creative Commons Attribution. Verify at connector build.

  - id: rba_tables
    name: RBA statistical tables
    owner: RBA
    access_method: CSV/XLS downloads
    licence_status: open
    personal_use: true
    frequency: daily to quarterly
    url: "https://www.rba.gov.au"
    notes: Free with attribution. Check copyright page at connector build.

  - id: prototype_prices
    name: Prototype price source (Yahoo Finance or Stooq)
    owner: third party
    access_method: unofficial downloads
    licence_status: personal_use_only
    personal_use: true
    frequency: daily
    url: "https://stooq.com"
    notes: Personal use only; replace with a licensed vendor if the evaluation (B-012) justifies it.

  - id: asic_short
    name: ASIC short position reports
    owner: ASIC
    access_method: CSV downloads
    licence_status: open
    personal_use: true
    frequency: daily
    url: "https://asic.gov.au"
    notes: Open government data. Verify terms at connector build.

  - id: gdelt
    name: GDELT news tone
    owner: GDELT Project
    access_method: bulk files / BigQuery
    licence_status: open
    personal_use: true
    frequency: daily
    url: "https://www.gdeltproject.org"
    notes: Phase 3.

  - id: google_trends
    name: Google Trends
    owner: Google
    access_method: check current official API status
    licence_status: verify
    personal_use: true
    frequency: weekly
    url: "https://trends.google.com"
    notes: Terms restrict automated access; verify before building.

  - id: reddit_api
    name: Reddit official API
    owner: Reddit
    access_method: OAuth API (approval required)
    licence_status: verify
    personal_use: true
    frequency: continuous
    url: "https://www.reddit.com"
    notes: Optional; decided after Phase 3 results.

  - id: x_api
    name: X (Twitter) API
    owner: X Corp
    access_method: paid API
    licence_status: restricted
    personal_use: false
    frequency: continuous
    url: "https://x.com"
    notes: Deferred - cost too high for the project budget.

  - id: hotcopper
    name: HotCopper forums
    owner: HotCopper
    access_method: none authorised
    licence_status: restricted
    personal_use: false
    frequency: continuous
    url: "https://www.hotcopper.com.au"
    notes: Scraping not permitted; would need a data licence.
EOF

cat > src/asxp/__init__.py << 'EOF'
"""ASX Economic and Alternative Intelligence Platform."""
__version__ = "0.1.0"
EOF

cat > src/asxp/__main__.py << 'EOF'
import sys

from .cli import main

sys.exit(main())
EOF

cat > src/asxp/registry.py << 'EOF'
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
EOF

cat > src/asxp/db.py << 'EOF'
"""DuckDB connection and schema (ADR-002, ADR-004)."""
from pathlib import Path

import duckdb

DB_PATH = Path("data/asx.duckdb")

DDL = [
    "CREATE SCHEMA IF NOT EXISTS meta",
    "CREATE SCHEMA IF NOT EXISTS econ",
    "CREATE SCHEMA IF NOT EXISTS mkt",
    """CREATE TABLE IF NOT EXISTS meta.series (
        series_id VARCHAR PRIMARY KEY, source_id VARCHAR, native_code VARCHAR,
        title VARCHAR, unit VARCHAR, frequency VARCHAR, seasonal_adj VARCHAR,
        geography VARCHAR, licence VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS meta.ingestion_run (
        run_id VARCHAR PRIMARY KEY, source_id VARCHAR, started_ts TIMESTAMP,
        finished_ts TIMESTAMP, status VARCHAR, rows_loaded BIGINT,
        raw_path VARCHAR, sha256 VARCHAR, source_url VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS econ.observation (
        series_id VARCHAR, period_end DATE, value DOUBLE, release_ts TIMESTAMP,
        retrieved_ts TIMESTAMP, status VARCHAR, run_id VARCHAR,
        PRIMARY KEY (series_id, period_end, retrieved_ts))""",
    """CREATE TABLE IF NOT EXISTS mkt.price_daily (
        instrument_id VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE,
        low DOUBLE, close DOUBLE, adj_close DOUBLE, volume DOUBLE,
        source_id VARCHAR, run_id VARCHAR,
        PRIMARY KEY (instrument_id, trade_date, source_id))""",
]


def connect(path=DB_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path))


def init_db(con):
    for statement in DDL:
        con.execute(statement)
EOF

cat > src/asxp/pipeline.py << 'EOF'
"""Pipeline skeleton: raw (bronze) -> database -> parquet (silver), with provenance."""
import csv
import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path

DUMMY_CSV = (
    "period_end,value\n"
    "2024-03-31,100.0\n"
    "2024-06-30,101.5\n"
    "2024-09-30,102.1\n"
    "2024-12-31,103.4\n"
)
DUMMY_SERIES_ID = "DUMMY.INDEX"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def ingest_dummy(con, data_dir="data"):
    """Load built-in test data. Safe to run repeatedly (idempotent)."""
    data_dir = Path(data_dir)
    raw = DUMMY_CSV.encode("utf-8")
    digest = sha256_bytes(raw)

    existing = con.execute(
        "SELECT run_id FROM meta.ingestion_run "
        "WHERE source_id = 'dummy' AND sha256 = ? AND status = 'success'",
        [digest],
    ).fetchone()
    if existing:
        return {"status": "skipped", "reason": "identical data already loaded",
                "run_id": existing[0], "rows": 0}

    started = _utc_now()
    run_id = uuid.uuid4().hex[:12]
    bronze_dir = data_dir / "bronze" / "dummy" / started.strftime("%Y-%m-%d")
    bronze_dir.mkdir(parents=True, exist_ok=True)
    raw_path = bronze_dir / f"dummy_{digest[:8]}.csv"
    raw_path.write_bytes(raw)

    try:
        rows = list(csv.DictReader(raw.decode("utf-8").splitlines()))
        con.execute(
            "INSERT OR IGNORE INTO meta.series VALUES (?,?,?,?,?,?,?,?,?)",
            [DUMMY_SERIES_ID, "dummy", "dummy", "Dummy test index", "index points",
             "quarterly", "none", "AU", "open"],
        )
        for r in rows:
            con.execute(
                "INSERT INTO econ.observation VALUES (?,?,?,?,?,?,?)",
                [DUMMY_SERIES_ID, r["period_end"], float(r["value"]),
                 started, started, "final", run_id],
            )
        silver_dir = data_dir / "silver" / "dummy"
        silver_dir.mkdir(parents=True, exist_ok=True)
        silver_path = silver_dir / f"observation_{run_id}.parquet"
        con.execute(
            f"COPY (SELECT * FROM econ.observation WHERE run_id = '{run_id}') "
            f"TO '{silver_path.as_posix()}' (FORMAT PARQUET)"
        )
        status = "success"
    except Exception:
        status = "failed"
        raise
    finally:
        con.execute(
            "INSERT INTO meta.ingestion_run VALUES (?,?,?,?,?,?,?,?,?)",
            [run_id, "dummy", started, _utc_now(), status,
             len(rows) if status == "success" else 0,
             str(raw_path), digest, "local://dummy"],
        )

    return {"status": "success", "run_id": run_id, "rows": len(rows),
            "raw_path": str(raw_path), "silver_path": str(silver_path)}
EOF

cat > src/asxp/cli.py << 'EOF'
"""Command line interface: asxp init-db | ingest <source> | health"""
import argparse

from . import db, pipeline, registry


def cmd_init_db(args):
    con = db.connect()
    db.init_db(con)
    print(f"Database ready: {db.DB_PATH}")
    return 0


def cmd_ingest(args):
    sources = registry.load_registry()
    try:
        registry.require_ingestible(sources, args.source)
    except (KeyError, PermissionError) as e:
        print(f"BLOCKED: {e}")
        return 2
    con = db.connect()
    db.init_db(con)
    if args.source == "dummy":
        print(pipeline.ingest_dummy(con))
        return 0
    print(f"No connector for '{args.source}' yet - it arrives in a later phase.")
    return 1


def cmd_health(args):
    problems = []
    try:
        sources = registry.load_registry()
        print(f"Registry: OK ({len(sources)} sources)")
    except Exception as e:
        problems.append(f"Registry problem: {e}")
    if not db.DB_PATH.exists():
        problems.append("Database not found. Run: asxp init-db")
    else:
        con = db.connect()
        tables = con.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            "WHERE table_schema IN ('meta','econ','mkt') ORDER BY 1"
        ).fetchall()
        print("Tables:", ", ".join(t[0] for t in tables))
        runs = con.execute(
            "SELECT source_id, status, rows_loaded, finished_ts "
            "FROM meta.ingestion_run ORDER BY finished_ts DESC LIMIT 5"
        ).fetchall()
        print("Recent runs:")
        for r in runs:
            print("  ", r)
        if not runs:
            print("   (none yet)")
    if problems:
        for p in problems:
            print("PROBLEM:", p)
        return 1
    print("HEALTH: OK")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="asxp")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the database and tables")
    p = sub.add_parser("ingest", help="ingest a source")
    p.add_argument("source")
    sub.add_parser("health", help="check the platform is healthy")
    args = parser.parse_args(argv)
    return {"init-db": cmd_init_db, "ingest": cmd_ingest, "health": cmd_health}[
        args.command
    ](args)
EOF

cat > tests/test_registry.py << 'EOF'
import pytest

from asxp import registry


def test_real_registry_loads_and_validates():
    sources = registry.load_registry()
    assert len(sources) >= 5


def test_restricted_source_is_blocked():
    sources = registry.load_registry()
    with pytest.raises(PermissionError):
        registry.require_ingestible(sources, "x_api")


def test_open_source_is_allowed():
    sources = registry.load_registry()
    assert registry.require_ingestible(sources, "dummy")["id"] == "dummy"


def test_unknown_source_raises():
    sources = registry.load_registry()
    with pytest.raises(KeyError):
        registry.require_ingestible(sources, "nope")


def test_missing_field_fails_validation():
    with pytest.raises(ValueError):
        registry.validate([{"id": "a"}])


def test_duplicate_ids_fail_validation():
    s = {
        "id": "a", "name": "n", "owner": "o", "access_method": "m",
        "licence_status": "open", "personal_use": True,
        "frequency": "daily", "url": "u",
    }
    with pytest.raises(ValueError):
        registry.validate([s, dict(s)])


def test_bad_licence_status_fails_validation():
    s = {
        "id": "a", "name": "n", "owner": "o", "access_method": "m",
        "licence_status": "whatever", "personal_use": True,
        "frequency": "daily", "url": "u",
    }
    with pytest.raises(ValueError):
        registry.validate([s])
EOF

cat > tests/test_pipeline.py << 'EOF'
import hashlib
from pathlib import Path

from asxp import db, pipeline


def make_con(tmp_path):
    con = db.connect(tmp_path / "test.duckdb")
    db.init_db(con)
    return con


def test_ingest_loads_rows(tmp_path):
    con = make_con(tmp_path)
    result = pipeline.ingest_dummy(con, data_dir=tmp_path / "data")
    assert result["status"] == "success"
    assert result["rows"] == 4
    assert con.execute("SELECT count(*) FROM econ.observation").fetchone()[0] == 4


def test_every_row_traces_to_raw_file(tmp_path):
    con = make_con(tmp_path)
    pipeline.ingest_dummy(con, data_dir=tmp_path / "data")
    raw_path, sha = con.execute(
        "SELECT raw_path, sha256 FROM meta.ingestion_run"
    ).fetchone()
    assert Path(raw_path).exists()
    assert hashlib.sha256(Path(raw_path).read_bytes()).hexdigest() == sha
    orphans = con.execute(
        "SELECT count(*) FROM econ.observation o "
        "LEFT JOIN meta.ingestion_run r USING (run_id) WHERE r.run_id IS NULL"
    ).fetchone()[0]
    assert orphans == 0


def test_ingest_is_idempotent(tmp_path):
    con = make_con(tmp_path)
    pipeline.ingest_dummy(con, data_dir=tmp_path / "data")
    second = pipeline.ingest_dummy(con, data_dir=tmp_path / "data")
    assert second["status"] == "skipped"
    assert con.execute("SELECT count(*) FROM econ.observation").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM meta.ingestion_run").fetchone()[0] == 1


def test_no_duplicate_keys(tmp_path):
    con = make_con(tmp_path)
    pipeline.ingest_dummy(con, data_dir=tmp_path / "data")
    dupes = con.execute(
        "SELECT count(*) FROM (SELECT series_id, period_end, retrieved_ts, count(*) c "
        "FROM econ.observation GROUP BY ALL HAVING c > 1)"
    ).fetchone()[0]
    assert dupes == 0


def test_silver_parquet_is_written(tmp_path):
    con = make_con(tmp_path)
    result = pipeline.ingest_dummy(con, data_dir=tmp_path / "data")
    path = result["silver_path"]
    n = con.execute(f"SELECT count(*) FROM read_parquet('{Path(path).as_posix()}')").fetchone()[0]
    assert n == 4
EOF

cat > docs/README.md << 'EOF'
# ASX Economic and Alternative Intelligence Platform

Personal research project. See the Foundation Document (v0.2) for architecture and plan.

## Everyday commands
    asxp init-db          # create the database and tables
    asxp ingest dummy     # run the test pipeline
    asxp health           # check everything is healthy
    pytest -q             # run all tests

## Folders
- config/sources.yaml : source registry (licence and access rules)
- src/asxp            : the code
- tests               : automated tests
- data                : local data (not stored in Git)
- docs                : documentation
EOF

cat > docs/decisions.md << 'EOF'
# Decision log
ADR-001 Bronze/silver/gold in Parquet | ADR-002 DuckDB, Postgres deferred | ADR-003 Polars for ETL, pandas at boundaries
ADR-004 Vintage-aware long-format observations | ADR-005 YAML source registry | ADR-006 CLI plus scheduler, Dagster later
ADR-007 Versioned sentiment scores | ADR-008 LLM answers only via tools | ADR-009 Personal research use only
ADR-010 Codespaces plus GitHub Actions | ADR-011 AI-authored code workflow | ADR-012 Dashboard private
ADR-013 Tactical 1-3 month first, strategic 6m+ second
ADR-014 (Phase 0) Plain pip and argparse used for the skeleton; uv, Typer and Polars arrive in Phase 1 when needed.
EOF

cat > docs/backlog.md << 'EOF'
# Backlog - Phase 0 checklist
- [x] B-001 Repository, pytest, CI
- [x] B-002 Source registry (initial)
- [x] B-003 Provenance (hashing, run log) in pipeline skeleton
- [x] B-004 DuckDB schemas
- [x] B-028 Codespaces setup
Next: Phase 1 (B-005 ABS connector, B-006 RBA connector, B-007 prices).
EOF

echo ""
echo "Files written."

# --- install and run ---
echo "Installing dependencies (about a minute)..."
pip install -e ".[dev]" --quiet

echo "Running tests..."
pytest -q

echo "Running the pipeline..."
asxp init-db
asxp ingest dummy
asxp ingest dummy
asxp ingest x_api || true
asxp health

echo "Saving to GitHub..."
git add -A
git commit -m "Phase 0: pipeline skeleton, source registry, tests" || true
git push || echo "Push did not complete - tell me and I will help."

echo ""
echo "DONE. Copy everything above this line and paste it back to me."
