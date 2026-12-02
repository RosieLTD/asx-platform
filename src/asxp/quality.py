"""Formal data-quality checks (B-009). Pure helpers plus run_quality(con, today)."""
from datetime import date, timedelta

# Longest normal gap (calendar days) between trading days: Easter and Christmas can reach 5.
MAX_TRADING_GAP_DAYS = 6
PRICE_STALE_DAYS = 5

# How old (days since period end) the newest observation may be before we call a series stale.
FREQ_LIMITS = [("daily", 10), ("month", 75), ("quarter", 150), ("annual", 450), ("year", 450)]
DEFAULT_LIMIT = 450


def find_gaps(dates, max_days=MAX_TRADING_GAP_DAYS):
    """Return [(previous_date, next_date, days)] where consecutive dates are further apart than max_days."""
    out = []
    ordered = sorted(dates)
    for a, b in zip(ordered, ordered[1:]):
        if (b - a).days > max_days:
            out.append((a, b, (b - a).days))
    return out


def missing_vs_benchmark(dates, bench_dates):
    """Benchmark trading days inside the instrument's own date range that the instrument lacks."""
    if not dates:
        return []
    have = set(dates)
    lo, hi = min(have), max(have)
    return sorted(d for d in bench_dates if lo <= d <= hi and d not in have)


def is_stale(last_date, today, max_days):
    return last_date is None or (today - last_date).days > max_days


def series_limit(frequency):
    f = (frequency or "").lower()
    for key, days in FREQ_LIMITS:
        if key in f:
            return days
    return DEFAULT_LIMIT


def run_quality(con, today=None):
    """Return a list of (level, check, detail); level is OK, WARN or FAIL."""
    today = today or date.today()
    res = []

    # 1. price data: stale, gaps, bad values, coverage against the ASX 200
    bench = [r[0] for r in con.execute(
        "SELECT trade_date FROM mkt.price_daily WHERE instrument_id = 'AXJO' ORDER BY 1").fetchall()]
    ids = [r[0] for r in con.execute("SELECT DISTINCT instrument_id FROM mkt.price_daily ORDER BY 1").fetchall()]
    if not ids:
        res.append(("FAIL", "prices", "no price data loaded"))
    for iid in ids:
        dates = [r[0] for r in con.execute(
            "SELECT trade_date FROM mkt.price_daily WHERE instrument_id = ? ORDER BY 1", [iid]).fetchall()]
        if is_stale(dates[-1], today, PRICE_STALE_DAYS):
            res.append(("WARN", f"stale price {iid}", f"last trading date {dates[-1]} ({(today - dates[-1]).days} days ago)"))
        gaps = find_gaps(dates)
        if gaps:
            g = gaps[0]
            res.append(("WARN", f"price gaps {iid}", f"{len(gaps)} gap(s) over {MAX_TRADING_GAP_DAYS} days, first {g[0]} to {g[1]}"))
        bad = con.execute(
            "SELECT count(*) FROM mkt.price_daily WHERE instrument_id = ? AND (close IS NULL OR close <= 0)",
            [iid]).fetchone()[0]
        if bad:
            res.append(("FAIL", f"bad prices {iid}", f"{bad} row(s) with missing or non-positive close"))
        if iid != "AXJO" and bench:
            miss = missing_vs_benchmark(dates, bench)
            # a few missing days are normal (different holidays or vendor gaps); many are not
            if len(miss) > 10:
                res.append(("WARN", f"coverage {iid}", f"missing {len(miss)} ASX 200 trading days inside its range, e.g. {miss[0]}"))
    dup = con.execute(
        "SELECT count(*) FROM (SELECT instrument_id, trade_date, source_id FROM mkt.price_daily "
        "GROUP BY ALL HAVING count(*) > 1)").fetchone()[0]
    if dup:
        res.append(("FAIL", "duplicate prices", f"{dup} duplicated key(s)"))

    # 2. economic series freshness
    stale = 0
    for sid, freq, last in con.execute(
        "SELECT s.series_id, s.frequency, max(o.period_end) FROM meta.series s "
        "LEFT JOIN econ.observation o USING (series_id) GROUP BY ALL").fetchall():
        if last is None:
            res.append(("WARN", f"empty series {sid}", "no observations"))
        elif (today - last).days > series_limit(freq):
            stale += 1
    if stale:
        res.append(("WARN", "stale series", f"{stale} series are older than their frequency allows (many are discontinued RBA/ABS series; see 'asxp checks')"))

    # 3. ingestion runs: latest run per source must have succeeded
    for src, status, ts in con.execute(
        "SELECT source_id, arg_max(status, started_ts), max(started_ts) FROM meta.ingestion_run GROUP BY 1").fetchall():
        if status not in ("success", "skipped"):
            res.append(("FAIL", f"ingestion {src}", f"latest run status '{status}' at {ts}"))

    if not any(level != "OK" for level, _, _ in res):
        res.append(("OK", "all checks", "no problems found"))
    return res
