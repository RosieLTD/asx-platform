from datetime import date, datetime

import pytest

from asxp import cli, db, release, shorts

SAMPLE = open("tests/fixtures/asic_short_sample.csv", "rb").read()


def make_con(tmp_path):
    con = db.connect(tmp_path / "s.duckdb")
    db.init_db(con)
    return con


def test_parse_csv_skips_bad_rows_and_reads_numbers():
    rows = shorts.parse_csv(SAMPLE, date(2026, 3, 11))
    assert [r["product_code"] for r in rows] == ["TDO", "4DX"]
    assert rows[0]["short_positions"] == 603578 and rows[0]["total_in_issue"] == 524226804
    assert rows[0]["pct_short"] == pytest.approx(0.11513681)


def test_parse_csv_rejects_unexpected_file():
    with pytest.raises(ValueError):
        shorts.parse_csv(b"<html>not a csv</html>", date(2026, 3, 11))


def test_weekdays_skip_weekends():
    days = list(shorts.weekdays(date(2026, 3, 6), date(2026, 3, 10)))
    assert days == [date(2026, 3, 6), date(2026, 3, 9), date(2026, 3, 10)]


def fake_fetcher(available):
    def f(d):
        return "u", (SAMPLE if d in available else None)
    return f


def test_ingest_range_loads_once_and_remembers_missing_days(tmp_path):
    con = make_con(tmp_path)
    avail = {date(2026, 3, 9), date(2026, 3, 10)}
    calls = []

    def fetcher(d):
        calls.append(d)
        return fake_fetcher(avail)(d)

    kw = dict(start=date(2026, 3, 6), end=date(2026, 3, 11), data_dir=str(tmp_path), pause=0,
              today=date(2026, 12, 1))
    r = shorts.ingest_range(con, fetcher=fetcher, **kw)
    assert r["status"] == "success" and r["new_days"] == 2 and r["new_rows"] == 4
    assert len(calls) == 4  # Mar 6, 9, 10, 11
    r2 = shorts.ingest_range(con, fetcher=fetcher, **kw)
    assert r2["new_days"] == 0 and len(calls) == 4  # loaded days and known-missing days are not fetched again
    assert con.execute("select count(*) from mkt.short_position_daily").fetchone()[0] == 4
    assert con.execute("select count(*) from meta.ingestion_run where source_id='asic_short'").fetchone()[0] == 2


def test_recent_missing_days_are_retried(tmp_path):
    con = make_con(tmp_path)
    calls = []

    def fetcher(d):
        calls.append(d)
        return "u", None

    kw = dict(start=date(2026, 12, 1), end=date(2026, 12, 2), data_dir=str(tmp_path), pause=0, today=date(2026, 12, 3))
    shorts.ingest_range(con, fetcher=fetcher, **kw)
    shorts.ingest_range(con, fetcher=fetcher, **kw)
    assert len(calls) == 4  # not yet published, so asked again


def test_failure_is_recorded_and_data_kept(tmp_path):
    con = make_con(tmp_path)

    def fetcher(d):
        if d == date(2026, 3, 10):
            raise OSError("network down")
        return "u", SAMPLE

    r = shorts.ingest_range(con, start=date(2026, 3, 9), end=date(2026, 3, 11), fetcher=fetcher,
                            data_dir=str(tmp_path), pause=0, today=date(2026, 12, 1))
    assert r["status"] == "failed" and r["new_days"] == 1


def test_market_ratio_and_release_rule(tmp_path):
    con = make_con(tmp_path)
    for code, s, i in [("AAA", 10.0, 100.0), ("BBB", 30.0, 100.0)]:
        con.execute("INSERT INTO mkt.short_position_daily VALUES (DATE '2026-03-10', ?, 'x', ?, ?, ?, 'asic_short', 'r')",
                    [code, s, i, s / i * 100])
    d, ratio, eq, n = shorts.market_ratio(con)[0]
    assert ratio == pytest.approx(0.2) and eq == pytest.approx(0.2) and n == 2
    cfg = release.load_release_config()
    assert release.assumed_release(cfg, "ASIC:SHORT:MKT", date(2026, 3, 10)) == date(2026, 3, 18)


def test_shorts_command_without_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    con = db.connect()
    db.init_db(con)
    con.close()
    assert cli.main(["shorts"]) == 1


def test_parse_older_utf16_tab_separated_file():
    text = ("Product\tProduct Code\tReported Short Positions\tTotal Product in Issue\t"
            "% of Total Product in Issue Reported as Short Positions\r\n"
            "3D ENERGI LTD ORDINARY\tTDO\t603578\t524226804\t.11513681\r\n")
    rows = shorts.parse_csv(text.encode("utf-16"), date(2018, 1, 2))
    assert len(rows) == 1 and rows[0]["product_code"] == "TDO" and rows[0]["short_positions"] == 603578


def test_parse_csv_treats_dash_placeholder_as_missing():
    from datetime import date
    from asxp.shorts import parse_csv
    raw = (b"Product,Product Code,Reported Short Positions,Total Product in Issue,"
           b"% of Total Product in Issue Reported as Short Positions\n"
           b"A CO,AAA,100,1000,10\nB CO,BBB,-,2000,-\nC CO,CCC,5,500,-\n")
    rows = parse_csv(raw, date(2024, 1, 2))
    assert [r["product_code"] for r in rows] == ["AAA", "CCC"]
    assert rows[1]["pct_short"] is None
