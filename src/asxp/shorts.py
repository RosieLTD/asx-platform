"""ASIC aggregated short positions (daily, per product). Personal research use only.

One CSV per reporting day: download.asic.gov.au/short-selling/RR<YYYYMMDD>-001-SSDailyAggShortPos.csv
Columns: Product, Product Code, Reported Short Positions, Total Product in Issue,
         % of Total Product in Issue Reported as Short Positions.
Published four trading days after the reporting day. A 404 means no file (weekend, holiday, or not yet published).
"""
import csv
import hashlib
import io
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SOURCE_ID = "asic_short"
URL = "https://download.asic.gov.au/short-selling/RR{ymd}-001-SSDailyAggShortPos.csv"
USER_AGENT = "Mozilla/5.0 (asx-platform personal research)"
DEFAULT_START = date(2020, 1, 1)
WORKERS = 6   # parallel downloads (ASIC is a public server: keep this small)
BATCH = 24
RECENT_RETRY_DAYS = 12  # recent days with no file may simply not be published yet


def weekdays(start, end):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def fetch_day(d, timeout=30, retries=2, sleep=time.sleep):
    """Return (url, bytes) or (url, None) when ASIC has no file for that day."""
    url = URL.format(ymd=d.strftime("%Y%m%d"))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return url, r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return url, None
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                sleep(3 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries:
                sleep(3 * (attempt + 1))
                continue
            raise


def _num(x):
    x = (x or "").strip().replace(",", "")
    if x in ("", "-", "--", "n/a", "N/A", "NA"):  # placeholders ASIC uses for "no value"
        return None
    try:
        return float(x)
    except ValueError:
        return None


def parse_csv(raw, d):
    """Parse one day's file into rows. Rows without a product code or numbers are skipped."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # older files are UTF-16 text
        text = raw.decode("utf-16", "replace")
    else:
        text = raw.decode("utf-8-sig", "replace")
    first_line = text.split("\n", 1)[0]
    delimiter = "\t" if "\t" in first_line and "," not in first_line else ","
    rdr = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = next(rdr, None)
    if not header or "Product Code" not in [h.strip() for h in header]:
        raise ValueError("unexpected header: " + (",".join(header)[:80] if header else "empty file"))
    rows = []
    for rec in rdr:
        if len(rec) < 5 or not rec[1].strip():
            continue
        short, issue, pct = _num(rec[2]), _num(rec[3]), _num(rec[4])
        if short is None or issue is None:
            continue
        rows.append({"position_date": d, "product_code": rec[1].strip(), "product": rec[0].strip(),
                     "short_positions": short, "total_in_issue": issue, "pct_short": pct})
    return rows


def _safe(fetcher, d):
    """Run a fetch and return (url, raw, error) so one failure does not discard the rest of the batch."""
    try:
        url, raw = fetcher(d)
        return url, raw, None
    except Exception as e:  # noqa: BLE001
        return None, None, e


def ingest_range(con, start=DEFAULT_START, end=None, data_dir="data", fetcher=fetch_day,
                 sleep=time.sleep, pause=0.5, today=None, now=None):
    """Download and load every weekday in start..end that is not already loaded. Safe to re-run."""
    today = today or datetime.now(timezone.utc).date()
    end = end or today
    raw_dir = Path(data_dir) / "bronze" / "asic_short"
    raw_dir.mkdir(parents=True, exist_ok=True)
    missing_path = raw_dir / "missing_days.txt"
    missing = set(missing_path.read_text().split()) if missing_path.exists() else set()
    have = {r[0] for r in con.execute("SELECT DISTINCT position_date FROM mkt.short_position_daily").fetchall()}
    run_id = str(uuid.uuid4())
    started = (now or datetime.now(timezone.utc)).replace(tzinfo=None)
    new_days = new_rows = fetched = 0
    status, error = "success", None
    todo = []
    for d in weekdays(start, end):
        recent = (today - d).days <= RECENT_RETRY_DAYS
        if d in have or (d.isoformat() in missing and not recent):
            continue
        todo.append(d)
    try:
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                results = list(pool.map(lambda d: _safe(fetcher, d), batch))  # parallel downloads, ordered loading
            for d, (_url, raw, err) in zip(batch, results):
                if err is not None:
                    raise err  # days before this one in the batch are already loaded
                fetched += 1
                if raw is None:
                    if (today - d).days > RECENT_RETRY_DAYS:
                        missing.add(d.isoformat())
                    continue
                rows = parse_csv(raw, d)
                (raw_dir / f"RR{d.strftime('%Y%m%d')}.csv").write_bytes(raw)
                con.executemany(
                    "INSERT OR REPLACE INTO mkt.short_position_daily VALUES (?,?,?,?,?,?,?,?)",
                    [[r["position_date"], r["product_code"], r["product"], r["short_positions"],
                      r["total_in_issue"], r["pct_short"], SOURCE_ID, run_id] for r in rows])
                new_days += 1
                new_rows += len(rows)
            missing_path.write_text("\n".join(sorted(missing)) + "\n")  # progress survives an interruption
            if pause:
                sleep(pause)
    except Exception as e:  # keep what we have; record the failure
        status, error = "failed", str(e)[:200]
    missing_path.write_text("\n".join(sorted(missing)) + "\n")
    finished = datetime.now(timezone.utc).replace(tzinfo=None)
    con.execute("INSERT INTO meta.ingestion_run VALUES (?,?,?,?,?,?,?,?,?)",
                [run_id, SOURCE_ID, started, finished, status, new_rows, str(raw_dir), None, URL.format(ymd="YYYYMMDD")])
    return {"status": status, "error": error, "days_fetched": fetched, "new_days": new_days, "new_rows": new_rows}


def market_ratio(con):
    """[(position_date, aggregate short ratio, equal-weighted mean pct, products)] from the loaded data."""
    return con.execute(
        "SELECT position_date, sum(short_positions) / sum(total_in_issue), avg(pct_short) / 100.0, count(*) "
        "FROM mkt.short_position_daily WHERE total_in_issue > 0 GROUP BY 1 ORDER BY 1").fetchall()
