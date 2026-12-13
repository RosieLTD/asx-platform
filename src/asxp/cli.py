"""Command line: asxp init-db | ingest <dummy|rba|prices> | health | find <text> | show <series_id> | price <id>"""
import argparse
import urllib.error

from . import abs_api, db, pipeline, prices, rba, registry

REGISTRY_IDS = {"rba": "rba_tables", "prices": "prototype_prices", "abs": "abs_data_api", "shorts": "asic_short"}


def cmd_init_db(args):
    con = db.connect()
    db.init_db(con)
    print(f"Database ready: {db.DB_PATH}")
    return 0


def _ingest_rba(con):
    failures = 0
    for t in rba.load_config():
        slug = t["slug"]
        try:
            result = rba.ingest_table(con, slug, watch=t.get("watch"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            failures += 1
            print(f"FAILED {slug}: {e}")
            continue
        print(f"{slug}: {result}")
        if result.get("missing_watch"):
            print(f"  WARNING: expected series not found in {slug}: {result['missing_watch']}")
    return 1 if failures else 0


def _ingest_prices(con):
    failures = 0
    for inst in prices.load_config():
        iid = inst["instrument_id"]
        try:
            r = prices.ingest_instrument(con, inst)
        except (urllib.error.URLError, OSError, ValueError) as e:
            failures += 1
            print(f"FAILED {iid}: {e}")
            continue
        line = f"{iid:<5} {inst['name'][:34]:<34} {r['status']:<8}"
        if r["status"] == "success":
            line += (f" new={r['new_rows']:>6} total={r['total_rows']:>6} "
                     f"{r['first_date']} to {r['last_date']} median_gap={r['median_gap']}d")
        print(line)
        for msg in r.get("issues", []):
            print(f"      NOT LOADED: {msg}")
        for msg in r.get("warnings", []):
            print(f"      warning: {msg}")
        if r["status"] == "failed":
            failures += 1
    return 1 if failures else 0


def _ingest_shorts(con, start):
    from datetime import date

    from asxp import shorts

    first = date.fromisoformat(start) if start else shorts.DEFAULT_START
    r = shorts.ingest_range(con, start=first)
    print(f"ASIC short positions: {r['status']}  days fetched {r['days_fetched']}  "
          f"new days {r['new_days']}  new rows {r['new_rows']}")
    if r["error"]:
        print(f"      stopped early: {r['error']}  (re-run to continue)")
    return 0 if r["status"] == "success" else 1


def _ingest_abs(con):
    failures = 0
    for ds in abs_api.load_config():
        try:
            r = abs_api.ingest_dataset(con, ds)
        except (urllib.error.URLError, OSError, ValueError) as e:
            failures += 1
            print(f"FAILED {ds['id']}: {e}  [{abs_api.BASE_URL.format(flow=ds['flow'], key=ds['key'])}]")
            continue
        if r["status"] == "skipped":
            print(f"{ds['id']}: unchanged since last load")
            continue
        print(f"{ds['id']}: {r['series_in_file']} series, {r['values_in_file']} values, "
              f"{r['new_rows']} new rows, {r['first_date']} to {r['last_date']}")
        for s in r["series_summary"][:14]:
            print(f"    {s['series_id']}  {s['title'][:80]}  {s['first']}..{s['last']} n={s['n']}")
        if r["series_in_file"] > 14:
            print(f"    ... and {r['series_in_file'] - 14} more series")
    return 1 if failures else 0


def cmd_checks(args):
    con = db.connect()
    print("Daily price moves larger than 15%:")
    rows = con.execute(
        "SELECT instrument_id, trade_date, prev, close, close / prev - 1 FROM ("
        "SELECT instrument_id, trade_date, close, lag(close) OVER "
        "(PARTITION BY instrument_id ORDER BY trade_date) AS prev FROM mkt.price_daily) t "
        "WHERE prev > 0 AND abs(close / prev - 1) > 0.15 ORDER BY instrument_id, trade_date").fetchall()
    for r in rows:
        print(f"   {r[0]:<5} {r[1]}  {r[2]} -> {r[3]}  ({r[4] * 100:+.1f}%)")
    if not rows:
        print("   none")
    print("Latest data by dataset:")
    for r in con.execute(
        "SELECT split_part(series_id, ':', 1) || ':' || split_part(series_id, ':', 2) AS dataset, "
        "count(DISTINCT series_id), min(period_end), max(period_end) "
        "FROM econ.observation GROUP BY 1 ORDER BY 1").fetchall():
        print(f"   {r[0]:<16} {r[1]:>3} series   {r[2]} to {r[3]}")
    return 0


def cmd_ingest(args):
    sources = registry.load_registry()
    registry_id = REGISTRY_IDS.get(args.source, args.source)
    try:
        registry.require_ingestible(sources, registry_id)
    except (KeyError, PermissionError) as e:
        print(f"BLOCKED: {e}")
        return 2
    con = db.connect()
    db.init_db(con)
    if args.source == "dummy":
        print(pipeline.ingest_dummy(con))
        return 0
    if args.source == "rba":
        return _ingest_rba(con)
    if args.source == "prices":
        return _ingest_prices(con)
    if args.source == "abs":
        return _ingest_abs(con)
    if args.source == "shorts":
        return _ingest_shorts(con, getattr(args, "start", None))
    print(f"No connector for '{args.source}' yet - it arrives in a later phase.")
    return 1


def cmd_health(args):
    problems = []
    try:
        sources = registry.load_registry()
        print(f"Registry: OK ({len(sources)} sources)")
    except Exception as e:
        problems.append(f"Registry problem: {e}")
    if not db.DB_PATH.exists():
        problems.append("Database not found. Run: asxp init-db")
    else:
        con = db.connect()
        db.init_db(con)
        tables = con.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            "WHERE table_schema IN ('meta','ref','econ','mkt') ORDER BY 1"
        ).fetchall()
        print("Tables:", ", ".join(t[0] for t in tables))
        n_series = con.execute("SELECT count(*) FROM meta.series").fetchone()[0]
        n_obs = con.execute("SELECT count(*) FROM econ.observation").fetchone()[0]
        print(f"Series loaded: {n_series}   Observations (all vintages): {n_obs}")
        cov = con.execute(
            "SELECT instrument_id, count(*), min(trade_date), max(trade_date) "
            "FROM mkt.price_daily GROUP BY 1 ORDER BY 1").fetchall()
        print("Price coverage:")
        for c in cov:
            print(f"   {c[0]:<5} {c[1]:>6} rows  {c[2]} to {c[3]}")
        if not cov:
            print("   (none yet)")
        runs = con.execute(
            "SELECT source_id, status, rows_loaded, finished_ts "
            "FROM meta.ingestion_run ORDER BY finished_ts DESC LIMIT 6"
        ).fetchall()
        print("Recent runs:")
        for r in runs:
            print("  ", r)
        if not runs:
            print("   (none yet)")
    if problems:
        for p in problems:
            print("PROBLEM:", p)
        return 1
    print("HEALTH: OK")
    return 0


def cmd_find(args):
    con = db.connect()
    like = f"%{args.text}%"
    rows = con.execute(
        "SELECT series_id, title, unit, frequency FROM meta.series "
        "WHERE series_id ILIKE ? OR title ILIKE ? ORDER BY series_id LIMIT 40",
        [like, like],
    ).fetchall()
    for r in rows:
        print(r)
    if not rows:
        print("No matching series.")
    return 0


def cmd_show(args):
    con = db.connect()
    meta = con.execute(
        "SELECT title, unit, frequency FROM meta.series WHERE series_id = ?",
        [args.series_id],
    ).fetchone()
    if not meta:
        print("Unknown series. Try: asxp find <text>")
        return 1
    print(f"{args.series_id}: {meta[0]} | unit: {meta[1]} | frequency: {meta[2]}")
    rows = con.execute(
        "SELECT period_end, arg_max(value, retrieved_ts) FROM econ.observation "
        "WHERE series_id = ? GROUP BY period_end ORDER BY period_end DESC LIMIT 5",
        [args.series_id],
    ).fetchall()
    for d, v in rows:
        print(f"  {d}  {v}")
    return 0


def cmd_price(args):
    con = db.connect()
    info = con.execute(
        "SELECT name FROM ref.instrument WHERE instrument_id = ?", [args.instrument_id]
    ).fetchone()
    if not info:
        print("Unknown instrument. Try one of: AXJO AXEJ AXMJ AXNJ AXDJ AXSJ AXHJ AXFJ AXIJ AXTJ AXUJ AXPJ")
        return 1
    print(f"{args.instrument_id}: {info[0]} (price index, daily close)")
    for d, c in con.execute(
        "SELECT trade_date, close FROM mkt.price_daily WHERE instrument_id = ? "
        "ORDER BY trade_date DESC LIMIT 5", [args.instrument_id]
    ).fetchall():
        print(f"  {d}  {c}")
    return 0


def cmd_dashboard(args):
    import importlib.util
    import subprocess
    import sys
    from pathlib import Path

    if importlib.util.find_spec("streamlit") is None:
        print("Streamlit is not installed. Run: pip install --only-binary=:all: streamlit")
        return 1
    app = Path(__file__).with_name("dashboard_app.py")
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app),
                            "--server.headless=true", "--server.port=8501"])


def cmd_dictionary(args):
    from pathlib import Path

    con = db.connect()
    lines = ["# Data dictionary", "",
             "Generated by `asxp dictionary` - do not edit by hand. Source rules live in config/sources.yaml.", "",
             "## Instruments (daily prices)", "",
             "| instrument_id | name | sector | rows | first | last |", "|---|---|---|---|---|---|"]
    for r in con.execute(
        "SELECT i.instrument_id, i.name, coalesce(i.sector, ''), count(p.trade_date), "
        "min(p.trade_date), max(p.trade_date) FROM ref.instrument i "
        "LEFT JOIN mkt.price_daily p USING (instrument_id) GROUP BY ALL ORDER BY 1").fetchall():
        lines.append("| " + " | ".join(str(x).replace("|", "/") for x in r) + " |")
    lines += ["", "## Series (RBA and ABS)", "",
              "| series_id | title | unit | frequency | adjustment | source | first | last |",
              "|---|---|---|---|---|---|---|---|"]
    rows = con.execute(
        "SELECT s.series_id, s.title, s.unit, s.frequency, s.seasonal_adj, s.source_id, "
        "min(o.period_end), max(o.period_end) FROM meta.series s "
        "LEFT JOIN econ.observation o USING (series_id) GROUP BY ALL ORDER BY s.series_id").fetchall()
    for r in rows:
        lines.append("| " + " | ".join(str(x).replace("|", "/") for x in r) + " |")
    out = Path("docs") / "data_dictionary.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {out} ({len(rows)} series)")
    return 0


def cmd_quality(args):
    from asxp import quality

    con = db.connect()
    db.init_db(con)
    results = quality.run_quality(con)
    for level, check, detail in results:
        print(f"{level:<5} {check:<28} {detail}")
    fails = sum(1 for r in results if r[0] == "FAIL")
    warns = sum(1 for r in results if r[0] == "WARN")
    print(f"QUALITY: {fails} failure(s), {warns} warning(s)")
    return 1 if fails else 0


def cmd_calendar(args):
    from datetime import date

    from asxp import release

    cfg = release.load_release_config()
    today = date.today()
    print(f"Upcoming verified releases (next 90 days from {today}):")
    rows = release.upcoming(cfg, today, 90)
    for r in rows:
        print(f"   {r['release']}  {r['dataset']:<8} reference {r['ref_period']}  {r['time']}")
    if not rows:
        print("   none on file - refresh config/release_calendar.yaml from the ABS release calendar")
    print("Assumed availability (days after period end, conservative):")
    for key, rule in cfg["rules"].items():
        print(f"   {key:<10} {rule['lag_days']:>3} days   {rule.get('note', '')}")
    return 0


def cmd_leadlag(args):
    from datetime import date

    from asxp import dashboard_data as dd, release, returns

    con = db.connect()
    cfg = release.load_release_config()
    start = date(2013, 7, 26)  # earlier sector data is weekly (ADR-027)
    obs = dd.load_series(con, args.series_id, date(1990, 1, 1))
    if not obs:
        print(f"No data for series {args.series_id}")
        return 1
    signal = returns.known_changes(obs, cfg, args.series_id)
    bench = returns.monthly_returns(dd.load_prices(con, ["AXJO"], start)["AXJO"])
    print(f"Signal: monthly change in {args.series_id}, counted from its assumed release date.")
    print("Target: sector return relative to the ASX 200 in a later month (price index, no dividends).")
    print(f"{'sector':<8}{'lag':>4}{'pairs':>7}{'corr':>8}   (rough 2-sigma bar)")
    lags = list(range(1, args.max_lag + 1))
    for iid, label in dd.load_instruments(con):
        if iid == "AXJO":
            continue
        sec = returns.relative_returns(returns.monthly_returns(dd.load_prices(con, [iid], start)[iid]), bench)
        for lag, n, c in returns.lead_lag(signal, sec, lags):
            if c is None:
                continue
            bar = returns.rough_threshold(n)
            mark = " *" if abs(c) > bar else ""
            print(f"{label:<8}{lag:>4}{n:>7}{c:>+8.2f}   ({bar:.2f}){mark}")
    print("* beyond the rough bar. With many sectors and lags tested, a few will pass by chance: treat as leads to test, not signals.")
    return 0


def cmd_scan(args):
    from datetime import date

    from asxp import dashboard_data as dd, release, returns

    con = db.connect()
    cfg = release.load_release_config()
    start = date(2013, 7, 26)  # earlier sector data is weekly (ADR-027)
    bench = returns.monthly_returns(dd.load_prices(con, ["AXJO"], start)["AXJO"])
    sectors = {}
    for iid, label in dd.load_instruments(con):
        if iid != "AXJO":
            sectors[label] = returns.relative_returns(
                returns.monthly_returns(dd.load_prices(con, [iid], start)[iid]), bench)
    months = sorted(bench)
    split_key = months[int(len(months) * args.train_share)]
    print(f"Months {returns.key_label(months[0])} to {returns.key_label(months[-1])}; "
          f"train before {returns.key_label(split_key)}, test from then on.")
    print("Signal = change in the macro series counted from its assumed release date; target = sector return vs ASX 200 "
          "k months later.")
    lags = list(range(1, args.max_lag + 1))
    held = []
    total_tests = total_sig = total_held = 0
    for label, sid, pct in dd.SCAN_SERIES:
        obs = dd.load_series(con, sid, date(1990, 1, 1))
        if not obs:
            continue
        if sid.startswith("RBA:F1:"):
            obs = returns.month_last(obs)
        signal = returns.known_changes(obs, cfg, sid, pct=pct)
        tests = sig = kept = 0
        for sec, target in sectors.items():
            for lag in lags:
                ntr, ctr, nte, cte = returns.split_corr(signal, target, lag, split_key)
                if ctr is None or cte is None:
                    continue
                tests += 1
                if abs(ctr) > returns.rough_threshold(ntr):
                    sig += 1
                    if ctr * cte > 0 and abs(cte) > returns.rough_threshold(nte):
                        kept += 1
                        held.append((abs(cte), label, sec, lag, ctr, cte, ntr, nte))
        total_tests += tests
        total_sig += sig
        total_held += kept
        print(f"{label[:44]:<45} tests {tests:>3}  strong in train {sig:>2}  still strong in test {kept:>2}")
    print(f"TOTAL tests {total_tests}; strong in train {total_sig} (about {total_tests * 0.05:.0f} expected by chance); "
          f"held up in test {total_held}.")
    for _a, label, sec, lag, ctr, cte, ntr, nte in sorted(held, reverse=True)[:10]:
        print(f"   {label[:30]:<30} {sec:<24} lag {lag}  train {ctr:+.2f} (n={ntr})  test {cte:+.2f} (n={nte})")
    print("Held-up pairs are leads worth a proper model test, not trading signals: costs, revisions and many comparisons remain.")
    return 0


def cmd_theory(args):
    from datetime import date

    import yaml

    from asxp import dashboard_data as dd, release, returns

    with open("config/theory_pairs.yaml", "r", encoding="utf-8") as f:
        spec = yaml.safe_load(f)
    con = db.connect()
    cfg = release.load_release_config()
    start = date(2013, 7, 26)
    bench = returns.monthly_returns(dd.load_prices(con, ["AXJO"], start)["AXJO"])
    labels = {label: iid for iid, label in dd.load_instruments(con) if iid != "AXJO"}
    months = sorted(bench)
    split_key = months[int(len(months) * 0.6)]
    print(f"Pre-registered {spec['registered']}. Train before {returns.key_label(split_key)}, test after. "
          "Expected sign fixed in advance.")
    combos = [(1, 1), (1, 3), (3, 3), (3, 6)]  # (signal window months, forward horizon months)
    n_tests = supported = reversed_ = 0
    sig_cache = {}
    for pair in spec["pairs"]:
        sid = pair["series"]
        if sid not in sig_cache:
            obs = dd.load_series(con, sid, date(1990, 1, 1))
            if sid.startswith("RBA:F1:"):
                obs = returns.month_last(obs)
            sig_cache[sid] = returns.known_changes(obs, cfg, sid, pct=pair["pct"])
        iid = labels[pair["sector"]]
        rel = returns.relative_returns(returns.monthly_returns(dd.load_prices(con, [iid], start)[iid]), bench)
        for w, h in combos:
            signal = returns.trailing_sum(sig_cache[sid], w)
            fwd = returns.forward_returns(rel, h)
            ntr, ctr, nte, cte = returns.split_corr_forward(signal, fwd, h, split_key)
            if ctr is None or cte is None:
                continue
            n_tests += 1
            sign = pair["sign"]
            ok_train = ctr * sign > 0 and abs(ctr) > returns.effective_bar(ntr, h)
            ok_test = cte * sign > 0 and abs(cte) > returns.effective_bar(nte, h)
            flip = cte * sign < 0 and abs(cte) > returns.effective_bar(nte, h)
            verdict = "SUPPORTED" if (ok_train and ok_test) else ("reversed in test" if flip else "")
            supported += verdict == "SUPPORTED"
            reversed_ += verdict == "reversed in test"
            print(f"{pair['name'][:20]:<20} {pair['sector'][:22]:<22} {'+' if sign > 0 else '-'} win{w} fwd{h}  "
                  f"train {ctr:+.2f} (n={ntr})  test {cte:+.2f} (n={nte})  {verdict}")
    print(f"TOTAL {n_tests} tests; supported in both periods: {supported}; reversed in test: {reversed_}.")
    print("Overlapping forward windows make samples smaller than they look; the bar already allows for this roughly. "
          "Supported pairs need a proper model test, not a trade.")
    return 0


def cmd_regime(args):
    from datetime import date

    import yaml

    from asxp import dashboard_data as dd, release, returns

    with open("config/theory_pairs.yaml", "r", encoding="utf-8") as f:
        spec = yaml.safe_load(f)
    con = db.connect()
    cfg = release.load_release_config()
    start = date(2013, 7, 26)
    bench = returns.monthly_returns(dd.load_prices(con, ["AXJO"], start)["AXJO"])
    labels = {label: iid for iid, label in dd.load_instruments(con) if iid != "AXJO"}
    split_key = returns.month_key(date(2021, 8, 1))  # chosen AFTER seeing the first theory result: post-hoc
    w, h = 3, 3  # one fixed combination for every pair, to limit the number of comparisons
    print(f"Regime check, signal window {w}m -> {h}m forward relative return. Split {returns.key_label(split_key)} "
          "(post-hoc, chosen after seeing results). Rolling window 36 months.")
    print(f"{'pair':<44}{'pre':>14}{'post':>14}  {'p(diff)':>8}  rolling: share with expected sign / range")
    sig_cache = {}
    differs = 0
    for pair in spec["pairs"]:
        sid = pair["series"]
        if sid not in sig_cache:
            obs = dd.load_series(con, sid, date(1990, 1, 1))
            if sid.startswith("RBA:F1:"):
                obs = returns.month_last(obs)
            sig_cache[sid] = returns.known_changes(obs, cfg, sid, pct=pair["pct"])
        iid = labels[pair["sector"]]
        rel = returns.relative_returns(returns.monthly_returns(dd.load_prices(con, [iid], start)[iid]), bench)
        signal = returns.trailing_sum(sig_cache[sid], w)
        fwd = returns.forward_returns(rel, h)
        n1, c1, n2, c2 = returns.pair_pre_post(signal, fwd, split_key)
        pv = returns.fisher_diff_p(c1, max(n1 // h, 4), c2, max(n2 // h, 4))
        roll = returns.rolling_corr(signal, fwd, 36)
        share = (sum(1 for _e, c in roll if c * pair["sign"] > 0) / len(roll)) if roll else None
        rng = f"{min(c for _e, c in roll):+.2f} to {max(c for _e, c in roll):+.2f}" if roll else "n/a"
        name = f"{pair['name'][:18]} -> {pair['sector'][:18]} ({'+' if pair['sign'] > 0 else '-'})"
        f1 = "n/a" if c1 is None else f"{c1:+.2f} (n={n1})"
        f2 = "n/a" if c2 is None else f"{c2:+.2f} (n={n2})"
        ps = "n/a" if pv is None else f"{pv:.3f}"
        differs += pv is not None and pv < 0.05
        print(f"{name:<44}{f1:>14}{f2:>14}  {ps:>8}  {'n/a' if share is None else f'{share:.0%}'} / {rng}")
    print(f"{differs} of {len(spec['pairs'])} pairs differ before vs after at p<0.05 "
          f"(about {len(spec['pairs']) * 0.05:.1f} expected by chance). Forward windows overlap, so p-values are rough.")
    return 0


def cmd_shorts(args):
    from datetime import date

    from asxp import dashboard_data as dd, release, returns, shorts

    con = db.connect()
    ratio = shorts.market_ratio(con)
    if not ratio:
        print("No short position data loaded. Run: asxp ingest shorts")
        return 1
    print(f"Short positions: {len(ratio)} reporting days, {ratio[0][0]} to {ratio[-1][0]}; "
          f"{ratio[-1][3]} products on the last day.")
    print(f"Latest market-wide short ratio {ratio[-1][1] * 100:.2f}% of shares on issue "
          f"(equal-weighted product average {ratio[-1][2] * 100:.2f}%).")
    # pre-registered (ADR-036): a rise in the market-wide short ratio is expected to precede weaker ASX 200 returns
    cfg = release.load_release_config()
    obs = returns.month_last([(d, r) for d, r, _e, _n in ratio])
    signal = returns.known_changes(obs, cfg, "ASIC:SHORT:MKT", pct=False)
    start = ratio[0][0]
    bench = returns.monthly_returns(dd.load_prices(con, ["AXJO"], start)["AXJO"])
    months = sorted(set(bench) & set(signal)) or sorted(bench)
    split_key = months[int(len(months) * 0.6)]
    print(f"Months {returns.key_label(months[0])} to {returns.key_label(months[-1])}; train before "
          f"{returns.key_label(split_key)}, test after. Expected sign: negative.")
    n_ok = 0
    for w, h in [(1, 1), (1, 3), (3, 3)]:
        sig = returns.trailing_sum(signal, w)
        fwd = returns.forward_returns(bench, h)
        ntr, ctr, nte, cte = returns.split_corr_forward(sig, fwd, h, split_key)
        if ctr is None or cte is None:
            print(f"win{w} fwd{h}: not enough data")
            continue
        ok = (ctr < 0 and abs(ctr) > returns.effective_bar(ntr, h)
              and cte < 0 and abs(cte) > returns.effective_bar(nte, h))
        n_ok += ok
        print(f"win{w} fwd{h}  train {ctr:+.2f} (n={ntr})  test {cte:+.2f} (n={nte})  {'SUPPORTED' if ok else ''}")
    print(f"{n_ok} of 3 supported in both periods. Small sample (a few years of monthly data): treat as a first look.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="asxp")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the database and tables")
    p = sub.add_parser("ingest", help="ingest a source (dummy, rba, prices, abs, shorts)")
    p.add_argument("source")
    p.add_argument("--start", default=None, help="first date for shorts, YYYY-MM-DD")
    sub.add_parser("health", help="check the platform is healthy")
    p = sub.add_parser("find", help="search loaded series by id or title")
    p.add_argument("text")
    p = sub.add_parser("show", help="show the latest values of a series")
    p.add_argument("series_id")
    p = sub.add_parser("price", help="show the latest closes for an instrument")
    p.add_argument("instrument_id")
    sub.add_parser("checks", help="list unusual price moves and data freshness")
    sub.add_parser("quality", help="run formal data-quality checks")
    sub.add_parser("calendar", help="show upcoming releases and assumed availability lags")
    p = sub.add_parser("leadlag", help="correlate a macro series change with later sector returns")
    p.add_argument("series_id")
    p.add_argument("--max-lag", type=int, default=3)
    p = sub.add_parser("scan", help="scan all macro series against sector returns with a train/test split")
    p.add_argument("--max-lag", type=int, default=3)
    p.add_argument("--train-share", type=float, default=0.6)
    sub.add_parser("theory", help="test pre-registered theory-led macro and sector pairs")
    sub.add_parser("regime", help="check whether theory-pair relationships change over time")
    sub.add_parser("shorts", help="summarise ASIC short positions and run the pre-registered market test")
    sub.add_parser("dashboard", help="start the private dashboard")
    sub.add_parser("dictionary", help="write docs/data_dictionary.md from the database")
    args = parser.parse_args(argv)
    return {
        "init-db": cmd_init_db, "ingest": cmd_ingest, "health": cmd_health,
        "find": cmd_find, "show": cmd_show, "price": cmd_price, "checks": cmd_checks, "shorts": cmd_shorts, "regime": cmd_regime, "theory": cmd_theory, "scan": cmd_scan, "leadlag": cmd_leadlag, "calendar": cmd_calendar, "quality": cmd_quality, "dashboard": cmd_dashboard, "dictionary": cmd_dictionary,
    }[args.command](args)
