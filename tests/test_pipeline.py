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
