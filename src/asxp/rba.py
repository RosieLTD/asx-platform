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
