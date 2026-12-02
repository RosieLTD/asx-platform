"""Index price connector.

Prototype source: Yahoo Finance chart data (unofficial; personal research use only).
These are PRICE indices: no dividends, so returns built from them are price returns.
Daily history is requested in 5-year windows because a single long request
comes back as monthly data.
"""
import csv
import hashlib
import json
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

SOURCE_ID = "prototype_prices"
CONFIG_PATH = Path("config/instruments.yaml")
USER_AGENT = "Mozilla/5.0 (asx-platform personal research)"
URL = ("https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
       "?period1={p1}&period2={p2}&interval=1d&includeAdjustedClose=true")
FIRST_DATE = date(1990, 1, 1)
CHUNK_YEARS = 5
REFETCH_DAYS = 14
COLUMNS = ["trade_date", "open", "high", "low", "close", "adj_close", "volume"]


def load_config(path=CONFIG_PATH):
    with open(path, "r", encoding="utf-8") as f:
        items = yaml.safe_load(f)["instruments"]
    for i in items:
        for k in ("instrument_id", "yahoo_symbol", "name", "kind"):
            if k not in i:
                raise ValueError(f"Instrument {i} is missing '{k}'")
        if not str(i["instrument_id"]).isalnum():
            raise ValueError(f"instrument_id must be letters/numbers only: {i['instrument_id']}")
    return items


def _epoch(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def windows(start, end, years=CHUNK_YEARS):
    """Split start..end into consecutive windows of about `years` years."""
    out, cur = [], start
    while cur <= end:
        nxt = date(cur.year + years, 1, 1)
        out.append((cur, min(nxt - timedelta(days=1), end)))
        cur = nxt
    return out


def fetch_chunk(symbol, start, end, timeout=60, retries=3, sleep=time.sleep):
    """Download one window. Returns (url, raw bytes)."""
    url = URL.format(symbol=urllib.parse.quote(symbol), p1=_epoch(start),
                     p2=_epoch(end + timedelta(days=2)))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return url, r.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):  # no data in this window (e.g. before the index existed)
                body = e.read()
                if body.lstrip().startswith(b"{"):
                    return url, body
                return url, b'{"chart":{"result":null,"error":{"code":"Not Found"}}}'
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                sleep(5 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries:
                sleep(5 * (attempt + 1))
                continue
            raise


def local_date(ts, tzname=None):
    """Convert a bar timestamp to the exchange-local trading date (Sydney)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts, ZoneInfo(tzname or "Australia/Sydney")).date()
    except Exception:  # no timezone database: ASX opens at 10:00, so +11h lands on the right day
        return (datetime.fromtimestamp(ts, timezone.utc) + timedelta(hours=11)).date()


def _val(q, key, i):
    seq = q.get(key) or []
    v = seq[i] if i < len(seq) else None
    return None if v is None else float(v)


def parse_chart(raw):
    """Parse one Yahoo chart response into a list of daily rows."""
    data = json.loads(raw.decode("utf-8"))
    result = (data.get("chart") or {}).get("result")
    if not result:
        return []
    res = result[0]
    stamps = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    adj_list = ((res["indicators"].get("adjclose") or [{}])[0]).get("adjclose") or []
    tzname = (res.get("meta") or {}).get("exchangeTimezoneName")
    rows = []
    for i, ts in enumerate(stamps):
        close = _val(q, "close", i)
        if close is None:
            continue
        adj = adj_list[i] if i < len(adj_list) and adj_list[i] is not None else close

        def clean(x):  # indices often report 0 for open/high/low/volume
            return None if x in (None, 0.0) else round(x, 2)

        rows.append({
            "trade_date": local_date(ts, tzname),
            "open": clean(_val(q, "open", i)),
            "high": clean(_val(q, "high", i)),
            "low": clean(_val(q, "low", i)),
            "close": round(close, 2),
            "adj_close": round(float(adj), 2),
            "volume": clean(_val(q, "volume", i)),
        })
    return rows


def check_rows(rows):
    """Return (issues, warnings, stats). Issues block loading; warnings are for you to see."""
    issues, warnings = [], []
    if not rows:
        return ["no price rows returned"], warnings, {}
    dates = [r["trade_date"] for r in rows]
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    median_gap = statistics.median(gaps) if gaps else None
    max_gap = max(gaps) if gaps else None
    stats = {"rows": len(rows), "first": dates[0], "last": dates[-1],
             "median_gap": median_gap, "max_gap": max_gap}
    if len(rows) >= 5 and median_gap is not None and median_gap > 4:
        issues.append(f"data is not daily (median gap {median_gap} days)")
    nonpos = [r for r in rows if r["close"] <= 0]
    if nonpos:
        issues.append(f"{len(nonpos)} rows with a non-positive close")
    if gaps and sum(1 for g in gaps if g > 5) / len(gaps) > 0.02:
        warnings.append("more than 2% of gaps exceed 5 days - part of the history may be weekly or monthly")
    elif max_gap is not None and max_gap > 10:
        warnings.append(f"longest gap between rows is {max_gap} days")
    bad_hl = [r for r in rows if r["high"] is not None and r["low"] is not None and r["high"] < r["low"]]
    if bad_hl:
        warnings.append(f"{len(bad_hl)} rows where high is below low")
    jumps = sum(1 for a, b in zip(rows, rows[1:]) if a["close"] > 0 and abs(b["close"] / a["close"] - 1) > 0.15)
    if jumps:
        warnings.append(f"{jumps} daily moves larger than 15% - worth checking")
    return issues, warnings, stats


def ingest_instrument(con, inst, data_dir="data", fetcher=fetch_chunk, today=None,
                      sleep=time.sleep, pause=1.0, now=None):
    """Load one instrument. First run loads everything; later runs fetch the recent weeks."""
    data_dir = Path(data_dir)
    today = today or datetime.now(timezone.utc).date()
    iid = inst["instrument_id"]
    con.execute("INSERT OR REPLACE INTO ref.instrument VALUES (?,?,?,?,?,?)",
                [iid, inst["name"], inst["kind"], inst.get("sector") or None,
                 inst["yahoo_symbol"], SOURCE_ID])
    last = con.execute(
        "SELECT max(trade_date) FROM mkt.price_daily WHERE instrument_id = ? AND source_id = ?",
        [iid, SOURCE_ID]).fetchone()[0]
    start = FIRST_DATE if last is None else max(FIRST_DATE, last - timedelta(days=REFETCH_DAYS))

    raws, url = [], None
    for w_start, w_end in windows(start, today):
        url, raw = fetcher(inst["yahoo_symbol"], w_start, w_end)
        raws.append(raw)
        sleep(pause)
    combined = b"\n".join(raws)
    digest = hashlib.sha256(combined).hexdigest()

    prior = con.execute(
        "SELECT run_id FROM meta.ingestion_run WHERE source_id = ? AND sha256 = ? AND status = 'success'",
        [SOURCE_ID, digest]).fetchone()
    if prior:
        return {"status": "skipped", "instrument_id": iid, "name": inst["name"],
                "reason": "identical download already loaded", "run_id": prior[0], "new_rows": 0}

    started = now or datetime.now(timezone.utc).replace(tzinfo=None)
    run_id = uuid.uuid4().hex[:12]
    bronze_dir = data_dir / "bronze" / SOURCE_ID / started.strftime("%Y-%m-%d")
    bronze_dir.mkdir(parents=True, exist_ok=True)
    raw_path = bronze_dir / f"{iid}_{digest[:8]}.jsonl"
    raw_path.write_bytes(combined)

    result = {"status": "failed", "instrument_id": iid, "name": inst["name"], "run_id": run_id,
              "new_rows": 0, "issues": [], "warnings": []}
    stage_path = None
    try:
        by_date = {}
        for raw in raws:
            for r in parse_chart(raw):
                by_date[r["trade_date"]] = r
        rows = [by_date[d] for d in sorted(by_date)]
        issues, warnings, stats = check_rows(rows)
        result["warnings"] = warnings
        if issues:
            result["issues"] = issues
        else:
            tmp_dir = data_dir / "tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            stage_path = tmp_dir / f"pstage_{run_id}.csv"
            with open(stage_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(COLUMNS)
                for r in rows:
                    w.writerow([r["trade_date"].isoformat()]
                               + ["" if r[c] is None else repr(r[c]) for c in COLUMNS[1:]])
            con.execute(
                "CREATE OR REPLACE TEMP TABLE pstage AS SELECT "
                "CAST(trade_date AS DATE) AS trade_date, CAST(open AS DOUBLE) AS open, "
                "CAST(high AS DOUBLE) AS high, CAST(low AS DOUBLE) AS low, "
                "CAST(close AS DOUBLE) AS close, CAST(adj_close AS DOUBLE) AS adj_close, "
                "CAST(volume AS DOUBLE) AS volume "
                f"FROM read_csv('{stage_path.as_posix()}', header=true, all_varchar=true)")
            con.execute(
                "CREATE OR REPLACE TEMP TABLE pchange AS SELECT s.* FROM pstage s "
                "LEFT JOIN mkt.price_daily p ON "
                f"p.instrument_id = '{iid}' AND p.source_id = '{SOURCE_ID}' AND p.trade_date = s.trade_date "
                "WHERE p.trade_date IS NULL OR p.close IS DISTINCT FROM s.close")
            con.execute(
                "INSERT OR REPLACE INTO mkt.price_daily "
                "SELECT ?, trade_date, open, high, low, close, adj_close, volume, ?, ? FROM pchange",
                [iid, SOURCE_ID, run_id])
            new_rows = con.execute(
                "SELECT count(*) FROM mkt.price_daily WHERE run_id = ?", [run_id]).fetchone()[0]
            total, first, last_d = con.execute(
                "SELECT count(*), min(trade_date), max(trade_date) FROM mkt.price_daily "
                "WHERE instrument_id = ? AND source_id = ?", [iid, SOURCE_ID]).fetchone()
            silver_dir = data_dir / "silver" / SOURCE_ID
            silver_dir.mkdir(parents=True, exist_ok=True)
            con.execute(
                f"COPY (SELECT * FROM mkt.price_daily WHERE instrument_id = '{iid}' "
                f"ORDER BY trade_date) TO '{(silver_dir / (iid + '.parquet')).as_posix()}' "
                "(FORMAT PARQUET)")
            result.update(status="success", new_rows=new_rows, total_rows=total,
                          first_date=first.isoformat(), last_date=last_d.isoformat(),
                          median_gap=stats["median_gap"], max_gap=stats["max_gap"],
                          raw_path=str(raw_path))
    finally:
        if stage_path is not None:
            stage_path.unlink(missing_ok=True)
        con.execute(
            "INSERT INTO meta.ingestion_run VALUES (?,?,?,?,?,?,?,?,?)",
            [run_id, SOURCE_ID, started, datetime.now(timezone.utc).replace(tzinfo=None),
             result["status"], result["new_rows"], str(raw_path), digest, url])
    return result
