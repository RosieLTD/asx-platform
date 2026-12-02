from datetime import date, datetime, timedelta

from asxp import cli, db, quality


def test_find_gaps_ignores_weekends_and_flags_long_gaps():
    d = [date(2024, 1, 2), date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 20)]
    assert quality.find_gaps(d) == [(date(2024, 1, 8), date(2024, 1, 20), 12)]


def test_missing_vs_benchmark_only_inside_range():
    bench = [date(2024, 1, i) for i in range(1, 8)]
    mine = [date(2024, 1, 3), date(2024, 1, 5), date(2024, 1, 7)]
    assert quality.missing_vs_benchmark(mine, bench) == [date(2024, 1, 4), date(2024, 1, 6)]
    assert quality.missing_vs_benchmark([], bench) == []


def test_staleness_and_series_limits():
    assert quality.is_stale(date(2024, 1, 1), date(2024, 1, 10), 5)
    assert not quality.is_stale(date(2024, 1, 8), date(2024, 1, 10), 5)
    assert quality.is_stale(None, date(2024, 1, 10), 5)
    assert quality.series_limit("Monthly") == 75
    assert quality.series_limit("Quarterly") == 150
    assert quality.series_limit("Daily") == 10
    assert quality.series_limit(None) == quality.DEFAULT_LIMIT


def make_con(tmp_path):
    con = db.connect(tmp_path / "q.duckdb")
    db.init_db(con)
    return con


def add_prices(con, iid, dates, close=100.0):
    for d in dates:
        con.execute("INSERT INTO mkt.price_daily VALUES (?, ?, NULL, NULL, NULL, ?, ?, NULL, 'x', 'r')", [iid, d, close, close])


def test_run_quality_clean_and_problem_cases(tmp_path):
    con = make_con(tmp_path)
    days = [date(2024, 1, 1) + timedelta(days=i) for i in range(10)]
    add_prices(con, "AXJO", days)
    out = quality.run_quality(con, today=date(2024, 1, 12))
    assert [r[0] for r in out] == ["OK"]
    # stale + bad value + failed run
    add_prices(con, "AXEJ", days[:3], close=0.0)
    con.execute("INSERT INTO meta.ingestion_run VALUES ('r1', 'prototype_prices', TIMESTAMP '2024-01-11 10:00', NULL, 'failed', 0, NULL, NULL, NULL)")
    out = quality.run_quality(con, today=date(2024, 3, 1))
    checks = {r[1] for r in out}
    assert "stale price AXEJ" in checks and "bad prices AXEJ" in checks and "ingestion prototype_prices" in checks
    assert any(r[0] == "FAIL" for r in out)


def test_quality_command_exit_codes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    con = db.connect()
    db.init_db(con)
    con.close()
    assert cli.main(["quality"]) == 1  # empty database has no prices: FAIL
