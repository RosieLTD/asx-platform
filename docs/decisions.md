# Decision log
ADR-001 Bronze/silver/gold in Parquet | ADR-002 DuckDB, Postgres deferred | ADR-003 Polars for ETL, pandas at boundaries
ADR-004 Vintage-aware long-format observations | ADR-005 YAML source registry | ADR-006 CLI plus scheduler, Dagster later
ADR-007 Versioned sentiment scores | ADR-008 LLM answers only via tools | ADR-009 Personal research use only
ADR-010 Codespaces plus GitHub Actions | ADR-011 AI-authored code workflow | ADR-012 Dashboard private
ADR-013 Tactical 1-3 month first, strategic 6m+ second
ADR-014 (Phase 0) Plain pip and argparse used; uv, Typer and Polars arrive when needed.
        Package versions loosened (duckdb>=1.4.1 etc.) because Codespaces runs a newer Python than planned
        and older pinned versions had no ready-made packages.
ADR-015 RBA series ids are namespaced as RBA:<TABLE>:<SERIESID> so daily and monthly tables never collide.
ADR-016 release_ts is left empty for RBA data until the release-calendar capture (B-008) is built.
