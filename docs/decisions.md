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
ADR-017 Prototype prices come from the Yahoo Finance chart endpoint (personal use only). Stooq returned a web page, not data, so it is not used.
        Daily history is requested in 5-year windows because one long request returns monthly data. Non-daily data is refused.
ADR-018 Bar timestamps are converted to the Sydney trading date (not the UTC date).
ADR-019 These are PRICE indices (no dividends). Sector returns exclude dividends until a vendor with accumulation indices is chosen (B-012).
ADR-020 Run price updates after the ASX close (after 5pm Sydney) so the last bar is a final close.
ADR-021 ABS data comes from the ABS Data API (CSV with labels). Series ids look like ABS:<DATAFLOW>:<dimension codes>, e.g. ABS:LF:M13.3.1599.20.AUS.M.
ADR-022 The ABS API serves only the latest (revised) numbers. Revisions are captured from our first download onward; earlier history is NOT point-in-time.
        Backtests that use ABS history must treat it as revised data (look-ahead risk) until release dates (B-008) and vintages accumulate.
ADR-023 Monthly CPI (dataflow CPI) is the tactical inflation signal; quarterly CPI (CPI_Q) provides the long seasonally adjusted history.
ADR-024 The dashboard is a private Streamlit app run inside the Codespace (port 8501 stays Private). It reads the database read-only.
ADR-025 Streamlit is installed with --only-binary so a missing prebuilt package fails fast instead of compiling for a long time.
ADR-026 Formal quality checks live in `asxp quality` (stale prices, gaps over 6 days, coverage against the ASX 200, bad values, duplicates, stale series, failed ingestion runs). FAIL returns exit code 1; WARN does not.
ADR-027 Sector index history from Yahoo is weekly (Fridays) from 2013-03-08 to 2013-07-26 and daily after that, found by `asxp quality`. Analysis and the dashboard start the all-sector view at 2013-07-26. The weekly stretch stays in the database but must not be used for daily-return statistics.
ADR-028 Release timing (B-008): release_ts stays NULL in the database (ADR-016). Analysis uses assumed_release() = period end + a conservative per-dataset lag from config/release_calendar.yaml, so a model never uses a value before it could have been public. Future release dates are copied from the ABS release calendar and the RBA Frequency of Statistical Releases page, with source URL and retrieval date. Historical lags are not verified; the rules were set from 2026-27 calendar entries plus a margin.
ADR-029 Paid-data comparison is a planned milestone (B-012), deferred until the models work end to end on free data. The plan is to train and evaluate the same models on the free price-only sector indices and on a paid dividend-inclusive, longer-history dataset, then compare out-of-sample accuracy to measure what the better data is worth against its cost (cap AUD 50 a month). Keep model code data-source agnostic so the swap is a configuration change, and keep the free-data results as the baseline.
ADR-030 `asxp scan` tests every macro series against sector returns relative to the ASX 200 at lags 1 to 3 months, fitting on the first 60 percent of months and checking on the rest. A pair counts as held up only if it is strong in training and the same sign and strong in the later test period. The count expected by chance is printed beside the result. This is the baseline the paid-data comparison (B-012) will be measured against.
ADR-031 First scan result (2026-12-13, free price-only data): 231 tests (7 macro series x 11 sectors x 3 lags). 12 were strong in the 2013-2021 training period, about the 12 expected by chance, and none held up in the 2021-2026 test period. Simple one-series macro changes do not predict next-month sector rotation on this data. This is the baseline for B-012. Next ideas: sector-specific theory-driven pairs (commodities vs Materials/Energy, rates vs Financials/REITs), multi-variable models, longer horizons (3 to 6 months), alternative data.
ADR-032 Theory-led tests (`asxp theory`) use pairs registered in config/theory_pairs.yaml before any result was seen, each with an expected sign and a stated reason. Four signal-window and horizon combinations are run for every pair (1m signal to 1m, 1m to 3m, 3m to 3m, 3m to 6m forward return). Training windows end before the split and test windows start after it. A pair counts as supported only if it has the expected sign and clears a rough significance bar in both periods. Pairs are never edited after results; new hypotheses are added as new entries.
