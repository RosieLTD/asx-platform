# Backlog
Phase 0 complete. Milestone 1 data in place: RBA tables (incl. daily cash rate), ASX 200 + 11 sector price indices, ABS CPI/unemployment/wages.
Done: B-011 dashboard, data dictionary, B-009 quality checks (`asxp quality`), B-008 release calendar (`asxp calendar`, conservative assumed availability).
Milestone 1 is complete once the release calendar is merged and CI is green.
Next: B-012 vendor evaluation (accumulation indices, longer sector history, dividends), then Phase 2 tactical signals.
Maintenance: refresh `verified_releases` in config/release_calendar.yaml each month (ABS calendar shows the next 6 months).
