# Backlog
Phase 0 complete. Milestone 1 data in place: RBA tables (incl. daily cash rate), ASX 200 + 11 sector price indices, ABS CPI/unemployment/wages.
Done: B-011 dashboard, data dictionary, B-009 quality checks (`asxp quality`), B-008 release calendar (`asxp calendar`, conservative assumed availability).
Milestone 1 is complete once the release calendar is merged and CI is green.
Now: Phase 2 tactical signals on free data (B-013 returns and lead-lag library, then regressions, short positions).
Planned milestone B-012 (after models work end to end): paid-data comparison. Train the same models on free price-only data and on paid accumulation indices with longer history, compare out-of-sample accuracy, and decide if the improvement justifies the cost (ADR-029).
Maintenance: refresh `verified_releases` in config/release_calendar.yaml each month (ABS calendar shows the next 6 months).
