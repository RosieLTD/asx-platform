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
