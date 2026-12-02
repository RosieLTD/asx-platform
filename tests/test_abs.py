import csv
import io
from datetime import date, datetime

import pytest

from asxp import abs_api, db

HEADER = ["STRUCTURE", "STRUCTURE_ID", "STRUCTURE_NAME", "ACTION", "MEASURE", "Measure", "SEX", "Sex",
          "AGE", "Age", "TSEST", "Adjustment Type", "REGION", "Region", "FREQ", "Frequency",
          "TIME_PERIOD", "Time Period", "OBS_VALUE", "Observation Value", "UNIT_MEASURE",
          "Unit of Measure", "UNIT_MULT", "Unit of Multiplier", "OBS_STATUS", "Observation Status",
          "OBS_COMMENT", "Observation Comment", "DECIMALS", "Decimals"]
DS = {"id": "labour_force", "flow": "LF", "key": "M13.3.1599.10+20+30.AUS.M"}


def make_csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADER)
    for tsest, tlabel, period, value in rows:
        w.writerow(["DATAFLOW", "ABS:LF(1.0.0)", "Labour Force", "I", "M13", "Unemployment rate",
                    "3", "Persons", "1599", "Total (age)", tsest, tlabel, "AUS", "Australia", "M", "Monthly",
                    period, "", value, "", "PCT", "Percent", "0", "Units", "", "", "", "", "1", "One"])
    return buf.getvalue().encode()


def fake(content):
    return lambda flow, key: ("https://example.test/" + flow, content)


def make_con(tmp_path):
    con = db.connect(tmp_path / "t.duckdb")
    db.init_db(con)
    return con


BASE_ROWS = [("20", "Seasonally Adjusted", "2026-08", "4.6"), ("20", "Seasonally Adjusted", "2026-09", "4.7"),
             ("20", "Seasonally Adjusted", "2026-10", "4.9"), ("30", "Trend", "2026-10", "4.8")]


def test_parse_period_formats():
    assert abs_api.parse_period("2026-10") == date(2026, 10, 31)
    assert abs_api.parse_period("2026-Q3") == date(2026, 9, 30)
    assert abs_api.parse_period("2026-Q1") == date(2026, 3, 31)
    assert abs_api.parse_period("2026") == date(2026, 12, 31)
    assert abs_api.parse_period("2026-02-15") == date(2026, 2, 15)
    assert abs_api.parse_period("garbage") is None


def test_parse_builds_series_and_skips_blanks():
    rows = BASE_ROWS + [("20", "Seasonally Adjusted", "2026-11", "")]
    p = abs_api.parse_dataset(make_csv(rows), "LF")
    assert [s["series_id"] for s in p["series"]] == ["ABS:LF:M13.3.1599.20.AUS.M", "ABS:LF:M13.3.1599.30.AUS.M"]
    assert len(p["observations"]) == 4
    s = p["series"][0]
    assert s["unit"] == "Percent" and s["frequency"] == "Monthly"
    assert s["adjustment"] == "Seasonally Adjusted" and s["geography"] == "Australia"
    assert "Unemployment rate" in s["title"]


def test_layout_change_fails_clearly():
    with pytest.raises(ValueError):
        abs_api.parse_dataset(b"a,b\n1,2\n", "LF")


def test_ingest_loads_skips_and_keeps_revision(tmp_path):
    con = make_con(tmp_path)
    r1 = abs_api.ingest_dataset(con, DS, data_dir=tmp_path / "data", fetcher=fake(make_csv(BASE_ROWS)),
                                now=datetime(2026, 12, 3, 9, 0, 0))
    assert r1["status"] == "success" and r1["new_rows"] == 4 and r1["series_in_file"] == 2
    r2 = abs_api.ingest_dataset(con, DS, data_dir=tmp_path / "data", fetcher=fake(make_csv(BASE_ROWS)))
    assert r2["status"] == "skipped"
    revised = [r if r[2] != "2026-09" else (r[0], r[1], r[2], "4.8") for r in BASE_ROWS]
    r3 = abs_api.ingest_dataset(con, DS, data_dir=tmp_path / "data", fetcher=fake(make_csv(revised)),
                                now=datetime(2026, 12, 4, 9, 0, 0))
    assert r3["new_rows"] == 1
    vintages = con.execute(
        "SELECT count(*) FROM econ.observation WHERE series_id = 'ABS:LF:M13.3.1599.20.AUS.M' "
        "AND period_end = DATE '2026-09-30'").fetchone()[0]
    assert vintages == 2
    assert con.execute("SELECT count(*) FROM meta.series").fetchone()[0] == 2


def test_failed_parse_is_logged(tmp_path):
    con = make_con(tmp_path)
    with pytest.raises(ValueError):
        abs_api.ingest_dataset(con, DS, data_dir=tmp_path / "data", fetcher=fake(b"not,a,table\n1,2,3\n"))
    assert con.execute("SELECT status FROM meta.ingestion_run").fetchone()[0] == "failed"


def test_dataset_config_loads():
    items = abs_api.load_config()
    assert {i["flow"] for i in items} == {"CPI", "CPI_Q", "LF", "WPI"}
