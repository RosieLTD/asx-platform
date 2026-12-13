"""DuckDB connection and schema (ADR-002, ADR-004)."""
from pathlib import Path

import duckdb

DB_PATH = Path("data/asx.duckdb")

DDL = [
    "CREATE SCHEMA IF NOT EXISTS meta",
    "CREATE SCHEMA IF NOT EXISTS ref",
    "CREATE SCHEMA IF NOT EXISTS econ",
    "CREATE SCHEMA IF NOT EXISTS mkt",
    """CREATE TABLE IF NOT EXISTS meta.series (
        series_id VARCHAR PRIMARY KEY, source_id VARCHAR, native_code VARCHAR,
        title VARCHAR, unit VARCHAR, frequency VARCHAR, seasonal_adj VARCHAR,
        geography VARCHAR, licence VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS meta.ingestion_run (
        run_id VARCHAR PRIMARY KEY, source_id VARCHAR, started_ts TIMESTAMP,
        finished_ts TIMESTAMP, status VARCHAR, rows_loaded BIGINT,
        raw_path VARCHAR, sha256 VARCHAR, source_url VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS ref.instrument (
        instrument_id VARCHAR PRIMARY KEY, name VARCHAR, kind VARCHAR,
        sector VARCHAR, source_symbol VARCHAR, source_id VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS econ.observation (
        series_id VARCHAR, period_end DATE, value DOUBLE, release_ts TIMESTAMP,
        retrieved_ts TIMESTAMP, status VARCHAR, run_id VARCHAR,
        PRIMARY KEY (series_id, period_end, retrieved_ts))""",
    """CREATE TABLE IF NOT EXISTS mkt.price_daily (
        instrument_id VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE,
        low DOUBLE, close DOUBLE, adj_close DOUBLE, volume DOUBLE,
        source_id VARCHAR, run_id VARCHAR,
        PRIMARY KEY (instrument_id, trade_date, source_id))""",
    """CREATE TABLE IF NOT EXISTS mkt.short_position_daily (
        position_date DATE, product_code VARCHAR, product VARCHAR,
        short_positions DOUBLE, total_in_issue DOUBLE, pct_short DOUBLE,
        source_id VARCHAR, run_id VARCHAR,
        PRIMARY KEY (position_date, product_code))""",
]


def connect(path=DB_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path))


def init_db(con):
    for statement in DDL:
        con.execute(statement)
