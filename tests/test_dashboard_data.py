from datetime import date, datetime, timedelta

from asxp import cli, dashboard_data as dd, db


def make_con(tmp_path):
    con = db.connect(tmp_path / "t.duckdb")
    db.init_db(con)
    return con


def test_rebase_starts_at_100():
    pts = [(date(2024, 1, 1), 50.0), (date(2024, 1, 2), 60.0)]
    assert dd.rebase(pts) == [(date(2024, 1, 1), 100.0), (date(2024, 1, 2), 120.0)]
    assert dd.rebase([]) == []


def test_relative_uses_matching_dates_only():
    sector = [(date(2024, 1, 1), 100.0), (date(2024, 1, 2), 110.0), (date(2024, 1, 3), 99.0)]
    bench = {date(2024, 1, 1): 100.0, date(2024, 1, 2): 100.0}
    assert dd.relative(sector, bench) == [(date(2024, 1, 1), 100.0), (date(2024, 1, 2), 110.0)]


def test_period_return_and_not_enough_history():
    pts = [(date(2024, 1, 1) + timedelta(days=i), 100.0 + i) for i in range(100)]
    r = dd.period_return(pts, 30)
    assert abs(r - (199.0 / 169.0 - 1)) < 1e-9
    assert dd.period_return(pts, 365) is None
    assert dd.period_return([], 30) is None


def test_load_prices_series_and_instruments(tmp_path):
    con = make_con(tmp_path)
    con.execute("INSERT INTO ref.instrument VALUES ('AXJO', 'S&P/ASX 200', 'index', NULL, '^AXJO', 'x')")
    con.execute("INSERT INTO ref.instrument VALUES ('AXEJ', 'S&P/ASX 200 Energy', 'sector', 'Energy', '^AXEJ', 'x')")
    for d, c in [(date(2024, 1, 2), 100.0), (date(2024, 1, 3), 101.0)]:
        con.execute("INSERT INTO mkt.price_daily VALUES ('AXJO', ?, NULL, NULL, NULL, ?, ?, NULL, 'x', 'r')", [d, c, c])
    for ts, v in [(datetime(2026, 1, 1), 4.0), (datetime(2026, 2, 1), 4.2)]:
        con.execute("INSERT INTO econ.observation VALUES ('S1', DATE '2025-12-31', ?, NULL, ?, 'final', 'r')", [v, ts])
    assert dd.load_instruments(con) == [("AXJO", "ASX 200"), ("AXEJ", "Energy")]
    assert dd.load_prices(con, ["AXJO"], date(2024, 1, 3))["AXJO"] == [(date(2024, 1, 3), 101.0)]
    assert dd.load_series(con, "S1", date(2025, 1, 1)) == [(date(2025, 12, 31), 4.2)]  # newest vintage


def test_dictionary_command_writes_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    con = db.connect()
    db.init_db(con)
    con.execute("INSERT INTO meta.series VALUES ('S1', 'src', 'n', 'A | B title', 'Percent', 'Monthly', 'SA', 'AU', 'open')")
    con.execute("INSERT INTO econ.observation VALUES ('S1', DATE '2025-12-31', 4.2, NULL, TIMESTAMP '2026-01-01', 'final', 'r')")
    con.close()
    assert cli.main(["dictionary"]) == 0
    text = (tmp_path / "docs" / "data_dictionary.md").read_text()
    assert "S1" in text and "A / B title" in text


def test_scan_series_have_release_rules():
    from asxp import release
    cfg = release.load_release_config()
    for _label, sid, _pct in dd.SCAN_SERIES:
        assert release.assumed_release(cfg, sid, date(2024, 1, 31)) is not None, sid
