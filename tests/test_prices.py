import json
from datetime import date, datetime, timedelta, timezone

import pytest

from asxp import db, prices

INST = {"instrument_id": "TEST", "yahoo_symbol": "^TEST", "name": "Test index",
        "kind": "index", "sector": ""}


def no_sleep(_):
    return None


def base_close(d):
    return 1000.0 + (d.toordinal() % 97)


def stamp(d):
    """23:00 UTC the day before = 10:00 Sydney open (summer)."""
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) - 3600


def chart_json(rows):
    closes = [c for _, c in rows]
    body = {"chart": {"result": [{
        "meta": {"exchangeTimezoneName": "Australia/Sydney"},
        "timestamp": [stamp(d) for d, _ in rows],
        "indicators": {
            "quote": [{"open": closes, "high": closes, "low": closes,
                       "close": closes, "volume": [0] * len(rows)}],
            "adjclose": [{"adjclose": closes}],
        }}], "error": None}}
    return json.dumps(body).encode()


def weekdays(s, e):
    return sum(1 for i in range((e - s).days + 1) if (s + timedelta(i)).weekday() < 5)


def make_fetcher(close_fn=base_close, monthly=False):
    def f(symbol, start, end):
        rows, d = [], start
        while d <= end:
            if (monthly and d.day == 1) or (not monthly and d.weekday() < 5):
                rows.append((d, close_fn(d)))
            d += timedelta(days=1)
        return "https://example.test/" + symbol, chart_json(rows)
    return f


def make_con(tmp_path):
    con = db.connect(tmp_path / "t.duckdb")
    db.init_db(con)
    return con


def run(con, tmp_path, fetcher, today):
    return prices.ingest_instrument(con, INST, data_dir=tmp_path / "data",
                                    fetcher=fetcher, today=today, sleep=no_sleep)


def test_windows_cover_range_without_gaps():
    w = prices.windows(date(1990, 1, 1), date(2026, 12, 2))
    assert w[0][0] == date(1990, 1, 1) and w[-1][1] == date(2026, 12, 2)
    for (_, e1), (s2, _) in zip(w, w[1:]):
        assert s2 == e1 + timedelta(days=1)


def test_sydney_open_stamp_gives_trading_date():
    assert prices.local_date(stamp(date(2026, 12, 2))) == date(2026, 12, 2)
    winter = int(datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp())  # 10:00 AEST
    assert prices.local_date(winter) == date(2026, 7, 1)


def test_parse_handles_missing_close_and_zero_open():
    body = {"chart": {"result": [{"timestamp": [stamp(date(2026, 1, 5)), stamp(date(2026, 1, 6))],
            "indicators": {"quote": [{"open": [0, 10.0], "high": [0, 11.0], "low": [0, 9.0],
                                      "close": [None, 10.5], "volume": [0, 0]}]}}]}}
    rows = prices.parse_chart(json.dumps(body).encode())
    assert len(rows) == 1 and rows[0]["close"] == 10.5 and rows[0]["volume"] is None


def test_parse_empty_result():
    assert prices.parse_chart(b'{"chart":{"result":null,"error":{"code":"Not Found"}}}') == []


def test_check_rows_rejects_monthly_data():
    rows = [{"trade_date": date(2024, m, 1), "open": None, "high": None, "low": None,
             "close": 100.0 + m, "adj_close": 100.0, "volume": None} for m in range(1, 11)]
    issues, _, _ = prices.check_rows(rows)
    assert any("not daily" in i for i in issues)


def test_check_rows_rejects_nonpositive_close():
    rows = [{"trade_date": date(2024, 1, d), "open": None, "high": None, "low": None,
             "close": 0.0 if d == 3 else 10.0, "adj_close": 10.0, "volume": None}
            for d in range(1, 8)]
    issues, _, _ = prices.check_rows(rows)
    assert any("non-positive" in i for i in issues)


def test_first_load_then_incremental(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "FIRST_DATE", date(2024, 1, 1))
    con = make_con(tmp_path)
    r1 = run(con, tmp_path, make_fetcher(), date(2024, 3, 29))
    assert r1["status"] == "success"
    assert r1["total_rows"] == weekdays(date(2024, 1, 1), date(2024, 3, 29))
    r2 = run(con, tmp_path, make_fetcher(), date(2024, 4, 12))
    assert r2["new_rows"] == weekdays(date(2024, 4, 1), date(2024, 4, 12))
    assert r2["total_rows"] == weekdays(date(2024, 1, 1), date(2024, 4, 12))


def test_rerun_same_day_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "FIRST_DATE", date(2024, 1, 1))
    con = make_con(tmp_path)
    run(con, tmp_path, make_fetcher(), date(2024, 3, 29))
    r2 = run(con, tmp_path, make_fetcher(), date(2024, 3, 29))
    assert r2["status"] in ("success", "skipped") and r2["new_rows"] == 0
    assert con.execute("SELECT count(*) FROM mkt.price_daily").fetchone()[0] == \
        weekdays(date(2024, 1, 1), date(2024, 3, 29))


def test_revised_close_is_updated_not_duplicated(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "FIRST_DATE", date(2024, 1, 1))
    con = make_con(tmp_path)
    run(con, tmp_path, make_fetcher(), date(2024, 3, 29))
    revised = make_fetcher(lambda d: base_close(d) + (5 if d == date(2024, 3, 20) else 0))
    r = run(con, tmp_path, revised, date(2024, 3, 29))
    assert r["new_rows"] == 1
    close = con.execute("SELECT close FROM mkt.price_daily WHERE trade_date = DATE '2024-03-20'").fetchone()[0]
    assert close == base_close(date(2024, 3, 20)) + 5
    assert con.execute("SELECT count(*) FROM mkt.price_daily").fetchone()[0] == \
        weekdays(date(2024, 1, 1), date(2024, 3, 29))


def test_monthly_data_is_rejected_and_logged(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "FIRST_DATE", date(2020, 1, 1))
    con = make_con(tmp_path)
    r = run(con, tmp_path, make_fetcher(monthly=True), date(2024, 3, 29))
    assert r["status"] == "failed" and r["issues"]
    assert con.execute("SELECT count(*) FROM mkt.price_daily").fetchone()[0] == 0
    assert con.execute("SELECT status FROM meta.ingestion_run").fetchone()[0] == "failed"


def test_every_price_row_traces_to_a_raw_file(tmp_path, monkeypatch):
    from pathlib import Path
    import hashlib
    monkeypatch.setattr(prices, "FIRST_DATE", date(2024, 1, 1))
    con = make_con(tmp_path)
    run(con, tmp_path, make_fetcher(), date(2024, 3, 29))
    orphans = con.execute(
        "SELECT count(*) FROM mkt.price_daily p LEFT JOIN meta.ingestion_run r USING (run_id) "
        "WHERE r.run_id IS NULL").fetchone()[0]
    assert orphans == 0
    raw_path, sha = con.execute("SELECT raw_path, sha256 FROM meta.ingestion_run").fetchone()
    assert hashlib.sha256(Path(raw_path).read_bytes()).hexdigest() == sha


def test_instrument_config_loads():
    items = prices.load_config()
    assert len(items) == 12 and items[0]["instrument_id"] == "AXJO"


def test_http_400_is_treated_as_empty_window(monkeypatch):
    import io
    import urllib.error

    def boom(req, timeout=60):
        raise urllib.error.HTTPError(
            "u", 400, "Bad Request", {},
            io.BytesIO(b'{"chart":{"result":null,"error":{"code":"Bad Request"}}}'))

    monkeypatch.setattr(prices.urllib.request, "urlopen", boom)
    url, raw = prices.fetch_chunk("^X", date(1990, 1, 1), date(1994, 12, 31), sleep=no_sleep)
    assert prices.parse_chart(raw) == []


def test_prices_are_rounded_to_two_decimals():
    body = {"chart": {"result": [{"timestamp": [stamp(date(2026, 1, 5))],
            "indicators": {"quote": [{"open": [1.0], "high": [2.0], "low": [1.0],
                                      "close": [9066.0996], "volume": [0]}]}}]}}
    rows = prices.parse_chart(json.dumps(body).encode())
    assert rows[0]["close"] == 9066.1
