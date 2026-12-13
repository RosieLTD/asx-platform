"""Data preparation for the dashboard (plain Python, easy to test)."""
from datetime import timedelta

# label -> series_id (all loaded in earlier steps)
MACRO_CHOICES = {
    "RBA cash rate target (daily, %)": "RBA:F1:FIRMMCRTD",
    "AUD/USD (daily)": "RBA:F11.1:FXRUSD",
    "Unemployment rate, seasonally adjusted (%)": "ABS:LF:M13.3.1599.20.AUS.M",
    "CPI annual change (%)": "ABS:CPI:3.10001.10.50.M",
    "Trimmed mean annual change (%)": "ABS:CPI:3.999902.20.50.M",
    "Wage Price Index annual change (%)": "ABS:WPI:3.THRPEB.7.TOT.10.AUS.Q",
    "RBA commodity price index (A$)": "RBA:I2:GRCPAIAD",
}


# Series used by `asxp scan`: (label, series_id, use percentage change instead of simple difference).
# Quarterly CPI indexes are used because monthly CPI only starts in April 2024 and F11 monthly AUD/USD goes back to 2010.
SCAN_SERIES = [
    ("RBA cash rate target (change, pts)", "RBA:F1:FIRMMCRTD", False),
    ("AUD/USD monthly (% change)", "RBA:F11:FXRUSD", True),
    ("Unemployment rate (change, pts)", "ABS:LF:M13.3.1599.20.AUS.M", False),
    ("CPI all groups, quarterly (% chg)", "ABS:CPI_Q:1.999901.20.50.Q", True),
    ("CPI trimmed mean, quarterly (% chg)", "ABS:CPI_Q:1.999902.20.50.Q", True),
    ("Wage Price Index annual chg (pts)", "ABS:WPI:3.THRPEB.7.TOT.10.AUS.Q", False),
    ("RBA commodity index (% change)", "RBA:I2:GRCPAIAD", True),
]


def load_instruments(con):
    """Return [(instrument_id, label)] with the ASX 200 first."""
    rows = con.execute(
        "SELECT instrument_id, name, sector FROM ref.instrument "
        "ORDER BY CASE WHEN kind = 'index' THEN 0 ELSE 1 END, name").fetchall()
    return [(i, (sector or "ASX 200")) for i, _name, sector in rows]


def load_prices(con, ids, start):
    out = {}
    for iid in ids:
        rows = con.execute(
            "SELECT trade_date, close FROM mkt.price_daily "
            "WHERE instrument_id = ? AND trade_date >= ? ORDER BY trade_date", [iid, start]).fetchall()
        out[iid] = [(d, float(c)) for d, c in rows]
    return out


def load_series(con, series_id, start):
    """Latest known value for each period (revisions are kept in the database; we show the newest)."""
    rows = con.execute(
        "SELECT period_end, arg_max(value, retrieved_ts) FROM econ.observation "
        "WHERE series_id = ? AND period_end >= ? GROUP BY period_end ORDER BY period_end",
        [series_id, start]).fetchall()
    return [(d, float(v)) for d, v in rows]


def rebase(points, base=100.0):
    if not points:
        return []
    first = points[0][1]
    return [(d, c * base / first) for d, c in points]


def relative(points, bench, base=100.0):
    """points / benchmark on matching dates (both already rebased to the same start)."""
    return [(d, v * base / bench[d]) for d, v in points if d in bench and bench[d]]


def period_return(points, days):
    """Price change over the last `days` calendar days, or None if there is not enough history."""
    if not points:
        return None
    last_d, last_c = points[-1]
    target = last_d - timedelta(days=days)
    base = None
    for d, c in points:
        if d <= target:
            base = c
        else:
            break
    if base is None or base == 0:
        return None
    return last_c / base - 1
