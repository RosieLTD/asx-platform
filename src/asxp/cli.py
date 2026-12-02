"""Command line interface: asxp init-db | ingest <source> | health"""
import argparse

from . import db, pipeline, registry


def cmd_init_db(args):
    con = db.connect()
    db.init_db(con)
    print(f"Database ready: {db.DB_PATH}")
    return 0


def cmd_ingest(args):
    sources = registry.load_registry()
    try:
        registry.require_ingestible(sources, args.source)
    except (KeyError, PermissionError) as e:
        print(f"BLOCKED: {e}")
        return 2
    con = db.connect()
    db.init_db(con)
    if args.source == "dummy":
        print(pipeline.ingest_dummy(con))
        return 0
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
        runs = con.execute(
            "SELECT source_id, status, rows_loaded, finished_ts "
            "FROM meta.ingestion_run ORDER BY finished_ts DESC LIMIT 5"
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


def main(argv=None):
    parser = argparse.ArgumentParser(prog="asxp")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the database and tables")
    p = sub.add_parser("ingest", help="ingest a source")
    p.add_argument("source")
    sub.add_parser("health", help="check the platform is healthy")
    args = parser.parse_args(argv)
    return {"init-db": cmd_init_db, "ingest": cmd_ingest, "health": cmd_health}[
        args.command
    ](args)
