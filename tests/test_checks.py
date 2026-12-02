from datetime import date

from asxp import cli, db


def test_checks_lists_large_price_moves(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    con = db.connect()
    db.init_db(con)
    closes = [(date(2024, 1, 1), 100.0), (date(2024, 1, 2), 101.0), (date(2024, 1, 3), 130.0)]
    for d, c in closes:
        con.execute("INSERT INTO mkt.price_daily VALUES ('ZZZ', ?, NULL, NULL, NULL, ?, ?, NULL, 'x', 'r')", [d, c, c])
    con.close()
    assert cli.main(["checks"]) == 0
    out = capsys.readouterr().out
    assert "ZZZ" in out and "2024-01-03" in out and "+28.7%" in out
