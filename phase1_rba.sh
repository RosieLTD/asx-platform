#!/usr/bin/env bash
# ASX platform - Milestone 1, step 1: RBA connector.
# Run from the repository root. Safe to re-run. Needs no new installs.
set -e

if [ ! -f pyproject.toml ] || [ ! -d src/asxp ]; then
  echo "ERROR: run this from the root of your asx-platform repository."
  exit 1
fi

mkdir -p tests/fixtures docs config

echo "Writing RBA connector files..."

cat > config/rba_tables.yaml << 'EOF'
# RBA statistical tables to download (CSV at rba.gov.au/statistics/tables/csv/<slug>-data.csv).
# 'watch' lists series we expect to find; the connector warns if one is missing.
tables:
  - slug: f1.1
    title: Interest rates and yields - money market - monthly
    watch: [FIRMMCRT]
  - slug: f11
    title: Exchange rates - monthly
    watch: [FXRUSD, FXRTWI]
  - slug: f11.1
    title: Exchange rates - daily
    watch: [FXRUSD, FXRTWI]
  - slug: i2
    title: Commodity prices
    watch: [GRCPAIAD]
EOF

cat > src/asxp/rba.py << 'EOF'
"""RBA statistical tables connector (CSV downloads from rba.gov.au)."""
import csv
import hashlib
import io
import urllib.request
import uuid
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

SOURCE_ID = "rba_tables"
BASE_URL = "https://www.rba.gov.au/statistics/tables/csv/{slug}-data.csv"
USER_AGENT = "asx-platform-research/0.1 (personal research use)"
CONFIG_PATH = Path("config/rba_tables.yaml")

DAY_FORMATS = ["%d-%b-%Y", "%d-%b-%y", "%d/%m/%Y", "%Y-%m-%d", "%d/%m/%y"]
MONTH_FORMATS = ["%b-%Y", "%b-%y", "%B %Y", "%m/%Y"]


def load_config(path=CONFIG_PATH):
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)["tables"]


def fetch_csv(slug, timeout=60):
    """Download one table. Returns (url, raw bytes)."""
    url = BASE_URL.format(slug=slug)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return url, resp.read()


def parse_date(text):
    t = text.strip()
    for fmt in DAY_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in MONTH_FORMATS:
        try:
            d = datetime.strptime(t, fmt).date()
            return date(d.year, d.month, monthrange(d.year, d.month)[1])
        except ValueError:
            pass
    return None


def _decode(raw):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def _cell(meta, label, col):
    row = meta.get(label)
    if row and col < len(row):
        return row[col].strip()
    return ""


def parse_table(raw):
    """Parse an RBA CSV. Finds the 'Series ID' row, so extra header lines are fine."""
    rows = list(csv.reader(io.StringIO(_decode(raw))))
    header_idx = None
    for i, r in enumerate(rows):
        if r and r[0].strip().lower() == "series id":
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(
            "Could not find a 'Series ID' row - the RBA file layout may have changed."
        )

    meta = {}
    for r in rows[:header_idx]:
        if r and r[0].strip():
            meta[r[0].strip().lower()] = r

    series = {}
    for col, sid in enumerate(c.strip() for c in rows[header_idx]):
        if col == 0 or not sid:
            continue
        series[col] = {
            "series_id": sid,
            "title": _cell(meta, "title", col),
            "unit": _cell(meta, "units", col),
            "frequency": _cell(meta, "frequency", col),
            "adjustment": _cell(meta, "type", col),
        }

    obs = {}
    for r in rows[header_idx + 1:]:
        if not r or not r[0].strip():
            continue
        d = parse_date(r[0])
        if d is None:
            continue
        for col, info in series.items():
            if col >= len(r):
                continue
            v = r[col].strip().replace(",", "")
            if v == "":
                continue
            try:
                obs[(info["series_id"], d)] = float(v)
            except ValueError:
                continue

    return {
        "series": list(series.values()),
        "observations": [(s, d, v) for (s, d), v in sorted(obs.items())],
        "header_lines": [",".join(r)[:160] for r in rows[: header_idx + 1]],
    }


def make_series_id(slug, native_id):
    return f"RBA:{slug.upper()}:{native_id}"


def ingest_table(con, slug, data_dir="data", fetcher=fetch_csv, watch=None, now=None):
    """Download one RBA table, store raw file, load new values (keeping revisions)."""
    data_dir = Path(data_dir)
    url, raw = fetcher(slug)
    digest = hashlib.sha256(raw).hexdigest()

    existing = con.execute(
        "SELECT run_id FROM meta.ingestion_run "
        "WHERE source_id = ? AND sha256 = ? AND status = 'success'",
        [SOURCE_ID, digest],
    ).fetchone()
    if existing:
        return {"status": "skipped", "slug": slug, "reason": "file unchanged since last load",
                "run_id": existing[0], "new_rows": 0}

    started = now or datetime.now(timezone.utc).replace(tzinfo=None)
    run_id = uuid.uuid4().hex[:12]
    bronze_dir = data_dir / "bronze" / SOURCE_ID / started.strftime("%Y-%m-%d")
    bronze_dir.mkdir(parents=True, exist_ok=True)
    raw_path = bronze_dir / f"{slug}_{digest[:8]}.csv"
    raw_path.write_bytes(raw)

    status, new_rows, parsed, silver_path = "failed", 0, None, None
    stage_path = None
    try:
        parsed = parse_table(raw)
        if not parsed["observations"]:
            raise ValueError("The file parsed but contained no numeric observations.")

        for s in parsed["series"]:
            con.execute(
                "INSERT OR REPLACE INTO meta.series VALUES (?,?,?,?,?,?,?,?,?)",
                [make_series_id(slug, s["series_id"]), SOURCE_ID, s["series_id"],
                 s["title"], s["unit"], s["frequency"], s["adjustment"], "AU",
                 "open (attribution: Reserve Bank of Australia)"],
            )

        tmp_dir = data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        stage_path = tmp_dir / f"stage_{run_id}.csv"
        with open(stage_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["series_id", "period_end", "value"])
            for sid, d, v in parsed["observations"]:
                w.writerow([make_series_id(slug, sid), d.isoformat(), repr(v)])
        con.execute(
            "CREATE OR REPLACE TEMP TABLE stage AS "
            "SELECT series_id, CAST(period_end AS DATE) AS period_end, "
            "CAST(value AS DOUBLE) AS value "
            f"FROM read_csv('{stage_path.as_posix()}', header=true, all_varchar=true)"
        )

        con.execute(
            """
            INSERT INTO econ.observation
            SELECT s.series_id, s.period_end, s.value, NULL,
                   CAST(? AS TIMESTAMP), 'final', CAST(? AS VARCHAR)
            FROM stage s
            LEFT JOIN (
                SELECT series_id, period_end, arg_max(value, retrieved_ts) AS last_value
                FROM econ.observation GROUP BY series_id, period_end
            ) l ON s.series_id = l.series_id AND s.period_end = l.period_end
            WHERE l.series_id IS NULL OR l.last_value IS DISTINCT FROM s.value
            """,
            [started, run_id],
        )
        new_rows = con.execute(
            "SELECT count(*) FROM econ.observation WHERE run_id = ?", [run_id]
        ).fetchone()[0]

        if new_rows > 0:
            silver_dir = data_dir / "silver" / SOURCE_ID
            silver_dir.mkdir(parents=True, exist_ok=True)
            silver_path = silver_dir / f"{slug}_{run_id}.parquet"
            con.execute(
                f"COPY (SELECT * FROM econ.observation WHERE run_id = '{run_id}') "
                f"TO '{silver_path.as_posix()}' (FORMAT PARQUET)"
            )
        status = "success"
    finally:
        if stage_path is not None:
            stage_path.unlink(missing_ok=True)
        con.execute(
            "INSERT INTO meta.ingestion_run VALUES (?,?,?,?,?,?,?,?,?)",
            [run_id, SOURCE_ID, started,
             datetime.now(timezone.utc).replace(tzinfo=None), status, new_rows,
             str(raw_path), digest, url],
        )

    dates = [d for _, d, _ in parsed["observations"]]
    found = {s["series_id"] for s in parsed["series"]}
    return {
        "status": "success", "slug": slug, "run_id": run_id, "url": url,
        "series_in_file": len(parsed["series"]),
        "values_in_file": len(parsed["observations"]),
        "new_rows": new_rows,
        "first_date": min(dates).isoformat(), "last_date": max(dates).isoformat(),
        "missing_watch": [w for w in (watch or []) if w not in found],
        "raw_path": str(raw_path),
    }
EOF

cat > src/asxp/cli.py << 'EOF'
"""Command line: asxp init-db | ingest <source> | health | find <text> | show <series_id>"""
import argparse
import urllib.error

from . import db, pipeline, rba, registry


def cmd_init_db(args):
    con = db.connect()
    db.init_db(con)
    print(f"Database ready: {db.DB_PATH}")
    return 0


def _ingest_rba(con):
    failures = 0
    for t in rba.load_config():
        slug = t["slug"]
        try:
            result = rba.ingest_table(con, slug, watch=t.get("watch"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            failures += 1
            print(f"FAILED {slug}: {e}")
            continue
        print(f"{slug}: {result}")
        if result.get("missing_watch"):
            print(f"  WARNING: expected series not found in {slug}: {result['missing_watch']}")
    return 1 if failures else 0


def cmd_ingest(args):
    sources = registry.load_registry()
    registry_id = "rba_tables" if args.source == "rba" else args.source
    try:
        registry.require_ingestible(sources, registry_id)
    except (KeyError, PermissionError) as e:
        print(f"BLOCKED: {e}")
        return 2
    con = db.connect()
    db.init_db(con)
    if args.source == "dummy":
        print(pipeline.ingest_dummy(con))
        return 0
    if args.source == "rba":
        return _ingest_rba(con)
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
        n_series = con.execute("SELECT count(*) FROM meta.series").fetchone()[0]
        n_obs = con.execute("SELECT count(*) FROM econ.observation").fetchone()[0]
        print(f"Series loaded: {n_series}   Observations (all vintages): {n_obs}")
        runs = con.execute(
            "SELECT source_id, status, rows_loaded, finished_ts "
            "FROM meta.ingestion_run ORDER BY finished_ts DESC LIMIT 8"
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


def cmd_find(args):
    con = db.connect()
    like = f"%{args.text}%"
    rows = con.execute(
        "SELECT series_id, title, unit, frequency FROM meta.series "
        "WHERE series_id ILIKE ? OR title ILIKE ? ORDER BY series_id LIMIT 40",
        [like, like],
    ).fetchall()
    for r in rows:
        print(r)
    if not rows:
        print("No matching series.")
    return 0


def cmd_show(args):
    con = db.connect()
    meta = con.execute(
        "SELECT title, unit, frequency FROM meta.series WHERE series_id = ?",
        [args.series_id],
    ).fetchone()
    if not meta:
        print("Unknown series. Try: asxp find <text>")
        return 1
    print(f"{args.series_id}: {meta[0]} | unit: {meta[1]} | frequency: {meta[2]}")
    rows = con.execute(
        "SELECT period_end, arg_max(value, retrieved_ts) FROM econ.observation "
        "WHERE series_id = ? GROUP BY period_end ORDER BY period_end DESC LIMIT 5",
        [args.series_id],
    ).fetchall()
    for d, v in rows:
        print(f"  {d}  {v}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="asxp")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the database and tables")
    p = sub.add_parser("ingest", help="ingest a source (dummy, rba)")
    p.add_argument("source")
    sub.add_parser("health", help="check the platform is healthy")
    p = sub.add_parser("find", help="search loaded series by id or title")
    p.add_argument("text")
    p = sub.add_parser("show", help="show the latest values of a series")
    p.add_argument("series_id")
    args = parser.parse_args(argv)
    return {
        "init-db": cmd_init_db, "ingest": cmd_ingest, "health": cmd_health,
        "find": cmd_find, "show": cmd_show,
    }[args.command](args)
EOF

cat > tests/fixtures/rba_sample.csv << 'EOF'
SYNTHETIC TEST TABLE (not real RBA data)
Title,Series one,Series two
Description,Test series,Test series
Frequency,Daily,Daily
Type,Original,Original
Units,Per cent,Index
,,
,,
Source,RBA,RBA
Publication date,03-Dec-2026,03-Dec-2026
Series ID,TESTONE,TESTTWO
01-Dec-2026,1.5,10.0
02-Dec-2026,1.6,
03-Dec-2026,1.7,12.0
EOF

cat > tests/test_rba.py << 'EOF'
from pathlib import Path
from datetime import date, datetime

import pytest

from asxp import db, rba

FIXTURE = Path(__file__).parent / "fixtures" / "rba_sample.csv"


def raw():
    return FIXTURE.read_bytes()


def fake_fetcher(content):
    return lambda slug: ("https://example.test/" + slug, content)


def make_con(tmp_path):
    con = db.connect(tmp_path / "t.duckdb")
    db.init_db(con)
    return con


def test_parse_finds_series_and_values():
    p = rba.parse_table(raw())
    assert [s["series_id"] for s in p["series"]] == ["TESTONE", "TESTTWO"]
    assert p["series"][0]["unit"] == "Per cent"
    assert len(p["observations"]) == 5  # one blank cell skipped


def test_parse_skips_blank_cells():
    p = rba.parse_table(raw())
    assert ("TESTTWO", date(2026, 12, 2), ) not in [(s, d) for s, d, _ in p["observations"]]


def test_parse_month_format_gives_month_end():
    assert rba.parse_date("Feb-2024") == date(2024, 2, 29)
    assert rba.parse_date("01-Mar-2024") == date(2024, 3, 1)
    assert rba.parse_date("31/03/2024") == date(2024, 3, 31)


def test_parse_fails_clearly_when_layout_changes():
    with pytest.raises(ValueError):
        rba.parse_table(b"a,b\n1,2\n")


def test_ingest_loads_and_is_idempotent(tmp_path):
    con = make_con(tmp_path)
    f = fake_fetcher(raw())
    r1 = rba.ingest_table(con, "t1", data_dir=tmp_path / "data", fetcher=f)
    assert r1["status"] == "success" and r1["new_rows"] == 5
    r2 = rba.ingest_table(con, "t1", data_dir=tmp_path / "data", fetcher=f)
    assert r2["status"] == "skipped"
    assert con.execute("SELECT count(*) FROM econ.observation").fetchone()[0] == 5


def test_revision_creates_new_vintage_not_overwrite(tmp_path):
    con = make_con(tmp_path)
    rba.ingest_table(con, "t1", data_dir=tmp_path / "data", fetcher=fake_fetcher(raw()),
                     now=datetime(2026, 12, 3, 9, 0, 0))
    revised = raw().replace(b"01-Dec-2026,1.5,10.0", b"01-Dec-2026,1.5,10.5")
    r = rba.ingest_table(con, "t1", data_dir=tmp_path / "data",
                         fetcher=fake_fetcher(revised), now=datetime(2026, 12, 4, 9, 0, 0))
    assert r["new_rows"] == 1
    vintages = con.execute(
        "SELECT count(*) FROM econ.observation "
        "WHERE series_id = 'RBA:T1:TESTTWO' AND period_end = DATE '2026-12-01'"
    ).fetchone()[0]
    assert vintages == 2


def test_missing_watch_series_is_reported(tmp_path):
    con = make_con(tmp_path)
    r = rba.ingest_table(con, "t1", data_dir=tmp_path / "data",
                         fetcher=fake_fetcher(raw()), watch=["TESTONE", "NOPE"])
    assert r["missing_watch"] == ["NOPE"]


def test_failed_parse_is_logged(tmp_path):
    con = make_con(tmp_path)
    with pytest.raises(ValueError):
        rba.ingest_table(con, "bad", data_dir=tmp_path / "data",
                         fetcher=fake_fetcher(b"not,a,table\n1,2,3\n"))
    status = con.execute("SELECT status FROM meta.ingestion_run").fetchone()[0]
    assert status == "failed"
EOF

cat > docs/decisions.md << 'EOF'
# Decision log
ADR-001 Bronze/silver/gold in Parquet | ADR-002 DuckDB, Postgres deferred | ADR-003 Polars for ETL, pandas at boundaries
ADR-004 Vintage-aware long-format observations | ADR-005 YAML source registry | ADR-006 CLI plus scheduler, Dagster later
ADR-007 Versioned sentiment scores | ADR-008 LLM answers only via tools | ADR-009 Personal research use only
ADR-010 Codespaces plus GitHub Actions | ADR-011 AI-authored code workflow | ADR-012 Dashboard private
ADR-013 Tactical 1-3 month first, strategic 6m+ second
ADR-014 (Phase 0) Plain pip and argparse used; uv, Typer and Polars arrive when needed.
        Package versions loosened (duckdb>=1.4.1 etc.) because Codespaces runs a newer Python than planned
        and older pinned versions had no ready-made packages.
ADR-015 RBA series ids are namespaced as RBA:<TABLE>:<SERIESID> so daily and monthly tables never collide.
ADR-016 release_ts is left empty for RBA data until the release-calendar capture (B-008) is built.
EOF

cat > docs/backlog.md << 'EOF'
# Backlog
Phase 0 complete (B-001 to B-004, B-028).
In progress: B-006 RBA connector (cash rate, FX, commodity index) - code written, awaiting real-data validation.
Next: B-007 prices, B-005 ABS, B-008 release calendar, B-009 quality checks.
EOF

git rm -q -f bootstrap_phase0.sh 2>/dev/null || true

echo ""
echo "Files written. Running tests..."
pytest -q

echo ""
echo "Downloading RBA tables (needs internet; takes a few seconds)..."
asxp ingest rba || echo "(Some tables failed - copy the lines above and paste them to me.)"

echo ""
for s in "RBA:F1.1:FIRMMCRT" "RBA:F11.1:FXRUSD" "RBA:F11:FXRUSD" "RBA:I2:GRCPAIAD"; do
  asxp show "$s" || true
done
echo ""
asxp health

echo ""
echo "Saving to GitHub..."
git add -A
git commit -m "Milestone 1: RBA connector" || true
git push || echo "Push did not complete - tell me and I will help."

echo ""
echo "DONE. Copy everything from 'Files written' down to here and paste it to me."
