"""Command line: asxp init-db | ingest <source> | health | find <text> | show <series_id>"""
import argparse
import urllib.error

from . import db, pipeline, rba, registry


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


def cmd_ingest(args):
    sources = registry.load_registry()
    registry_id = "rba_tables" if args.source == "rba" else args.source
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
        tables = con.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            "WHERE table_schema IN ('meta','econ','mkt') ORDER BY 1"
        ).fetchall()
        print("Tables:", ", ".join(t[0] for t in tables))
        n_series = con.execute("SELECT count(*) FROM meta.series").fetchone()[0]
        n_obs = con.execute("SELECT count(*) FROM econ.observation").fetchone()[0]
        print(f"Series loaded: {n_series}   Observations (all vintages): {n_obs}")
        runs = con.execute(
            "SELECT source_id, status, rows_loaded, finished_ts "
            "FROM meta.ingestion_run ORDER BY finished_ts DESC LIMIT 8"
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


def main(argv=None):
    parser = argparse.ArgumentParser(prog="asxp")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the database and tables")
    p = sub.add_parser("ingest", help="ingest a source (dummy, rba)")
    p.add_argument("source")
    sub.add_parser("health", help="check the platform is healthy")
    p = sub.add_parser("find", help="search loaded series by id or title")
    p.add_argument("text")
    p = sub.add_parser("show", help="show the latest values of a series")
    p.add_argument("series_id")
    args = parser.parse_args(argv)
    return {
        "init-db": cmd_init_db, "ingest": cmd_ingest, "health": cmd_health,
        "find": cmd_find, "show": cmd_show,
    }[args.command](args)
