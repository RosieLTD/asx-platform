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
