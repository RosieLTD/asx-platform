"""ABS Data API connector (SDMX REST, CSV with labels)."""
import csv
import hashlib
import io
import re
import time
import urllib.error
import urllib.request
import uuid
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

SOURCE_ID = "abs_data_api"
BASE_URL = "https://data.api.abs.gov.au/rest/data/ABS,{flow}/{key}?format=csvfilewithlabels"
USER_AGENT = "asx-platform-research/0.1 (personal research use)"
CONFIG_PATH = Path("config/abs_datasets.yaml")


def load_config(path=CONFIG_PATH):
    with open(path, "r", encoding="utf-8") as f:
        items = yaml.safe_load(f)["datasets"]
    for i in items:
        for k in ("id", "flow", "key"):
            if k not in i:
                raise ValueError(f"Dataset {i} is missing '{k}'")
    return items


def fetch_dataset(flow, key, timeout=180, retries=2, sleep=time.sleep):
    """Download one dataset as CSV. Returns (url, raw bytes)."""
    url = BASE_URL.format(flow=flow, key=key)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return url, r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                sleep(5 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries:
                sleep(5 * (attempt + 1))
                continue
            raise


def parse_period(text):
    """Turn an ABS period (2026-10, 2026-Q3, 2026, 2026-10-15) into a period-end date."""
    t = text.strip()
    m = re.fullmatch(r"(\d{4})-Q([1-4])", t)
    if m:
        y, mo = int(m[1]), int(m[2]) * 3
        return date(y, mo, monthrange(y, mo)[1])
    m = re.fullmatch(r"(\d{4})-(\d{2})", t)
    if m:
        y, mo = int(m[1]), int(m[2])
        return date(y, mo, monthrange(y, mo)[1])
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{4})", t)
    if m:
        return date(int(m[1]), 12, 31)
    return None


def parse_dataset(raw, flow):
    """Parse ABS CSV-with-labels. Dimension columns sit between ACTION and TIME_PERIOD, as code/label pairs."""
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig", errors="replace"))))
    if not rows:
        raise ValueError("Empty response from the ABS.")
    header = rows[0]
    if "TIME_PERIOD" not in header or "OBS_VALUE" not in header:
        raise ValueError("Could not find TIME_PERIOD/OBS_VALUE columns - the ABS file layout may have changed.")
    t_idx, v_idx = header.index("TIME_PERIOD"), header.index("OBS_VALUE")
    dim_cols = list(range(4, t_idx, 2))
    if not dim_cols or any(header[c] != header[c].upper() for c in dim_cols):
        raise ValueError("Unexpected ABS column layout - tell Claude.")
    unit_idx = header.index("UNIT_MEASURE") if "UNIT_MEASURE" in header else None

    series, obs = {}, {}
    for r in rows[1:]:
        if len(r) <= v_idx or not r[v_idx].strip():
            continue
        d = parse_period(r[t_idx])
        if d is None:
            continue
        try:
            v = float(r[v_idx])
        except ValueError:
            continue
        key = ".".join(r[c] for c in dim_cols)
        sid = f"ABS:{flow}:{key}"
        if sid not in series:
            dims = {header[c]: (r[c], r[c + 1] if c + 1 < len(r) else "") for c in dim_cols}
            unit = ""
            if unit_idx is not None and unit_idx < len(r):
                unit = (r[unit_idx + 1] if unit_idx + 1 < len(r) else "") or r[unit_idx]
            series[sid] = {
                "series_id": sid, "native_code": key,
                "title": " | ".join(lab for name, (code, lab) in dims.items() if name != "FREQ" and lab),
                "unit": unit,
                "frequency": dims.get("FREQ", ("", ""))[1],
                "adjustment": dims.get("TSEST", ("", ""))[1],
                "geography": dims.get("REGION", ("", "Australia"))[1] or "Australia",
            }
        obs[(sid, d)] = v
    return {"series": list(series.values()),
            "observations": [(s, d, v) for (s, d), v in sorted(obs.items())]}


def ingest_dataset(con, ds, data_dir="data", fetcher=fetch_dataset, now=None):
    """Download one ABS dataset, store the raw file, load new values (revisions kept as new vintages)."""
    data_dir = Path(data_dir)
    url, raw = fetcher(ds["flow"], ds["key"])
    digest = hashlib.sha256(raw).hexdigest()
    existing = con.execute(
        "SELECT run_id FROM meta.ingestion_run WHERE source_id = ? AND sha256 = ? AND status = 'success'",
        [SOURCE_ID, digest]).fetchone()
    if existing:
        return {"status": "skipped", "id": ds["id"], "run_id": existing[0], "new_rows": 0}

    started = now or datetime.now(timezone.utc).replace(tzinfo=None)
    run_id = uuid.uuid4().hex[:12]
    bronze_dir = data_dir / "bronze" / SOURCE_ID / started.strftime("%Y-%m-%d")
    bronze_dir.mkdir(parents=True, exist_ok=True)
    raw_path = bronze_dir / f"{ds['id']}_{digest[:8]}.csv"
    raw_path.write_bytes(raw)

    status, new_rows, parsed, stage_path = "failed", 0, None, None
    try:
        parsed = parse_dataset(raw, ds["flow"])
        if not parsed["observations"]:
            raise ValueError("The file parsed but contained no numeric observations.")
        for s in parsed["series"]:
            con.execute(
                "INSERT OR REPLACE INTO meta.series VALUES (?,?,?,?,?,?,?,?,?)",
                [s["series_id"], SOURCE_ID, s["native_code"], s["title"], s["unit"], s["frequency"],
                 s["adjustment"], s["geography"],
                 "open (Creative Commons Attribution: Australian Bureau of Statistics)"])
        tmp_dir = data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        stage_path = tmp_dir / f"astage_{run_id}.csv"
        with open(stage_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["series_id", "period_end", "value"])
            for sid, d, v in parsed["observations"]:
                w.writerow([sid, d.isoformat(), repr(v)])
        con.execute(
            "CREATE OR REPLACE TEMP TABLE stage AS SELECT series_id, CAST(period_end AS DATE) AS period_end, "
            "CAST(value AS DOUBLE) AS value "
            f"FROM read_csv('{stage_path.as_posix()}', header=true, all_varchar=true)")
        con.execute(
            """
            INSERT INTO econ.observation
            SELECT s.series_id, s.period_end, s.value, NULL, CAST(? AS TIMESTAMP), 'final', CAST(? AS VARCHAR)
            FROM stage s
            LEFT JOIN (
                SELECT series_id, period_end, arg_max(value, retrieved_ts) AS last_value
                FROM econ.observation GROUP BY series_id, period_end
            ) l ON s.series_id = l.series_id AND s.period_end = l.period_end
            WHERE l.series_id IS NULL OR l.last_value IS DISTINCT FROM s.value
            """, [started, run_id])
        new_rows = con.execute("SELECT count(*) FROM econ.observation WHERE run_id = ?", [run_id]).fetchone()[0]
        if new_rows > 0:
            silver_dir = data_dir / "silver" / SOURCE_ID
            silver_dir.mkdir(parents=True, exist_ok=True)
            con.execute(
                f"COPY (SELECT * FROM econ.observation WHERE run_id = '{run_id}') "
                f"TO '{(silver_dir / (ds['id'] + '_' + run_id + '.parquet')).as_posix()}' (FORMAT PARQUET)")
        status = "success"
    finally:
        if stage_path is not None:
            stage_path.unlink(missing_ok=True)
        con.execute(
            "INSERT INTO meta.ingestion_run VALUES (?,?,?,?,?,?,?,?,?)",
            [run_id, SOURCE_ID, started, datetime.now(timezone.utc).replace(tzinfo=None), status, new_rows,
             str(raw_path), digest, url])

    per = {}
    for sid, d, v in parsed["observations"]:
        e = per.setdefault(sid, [d, d, 0])
        e[0], e[1], e[2] = min(e[0], d), max(e[1], d), e[2] + 1
    titles = {s["series_id"]: s["title"] for s in parsed["series"]}
    summary = [{"series_id": sid, "title": titles[sid], "first": e[0].isoformat(),
                "last": e[1].isoformat(), "n": e[2]} for sid, e in per.items()]
    return {"status": "success", "id": ds["id"], "run_id": run_id, "new_rows": new_rows,
            "series_in_file": len(parsed["series"]), "values_in_file": len(parsed["observations"]),
            "first_date": min(s["first"] for s in summary), "last_date": max(s["last"] for s in summary),
            "series_summary": summary, "raw_path": str(raw_path)}
