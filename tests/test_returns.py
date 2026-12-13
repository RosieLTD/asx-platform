from datetime import date

import pytest

from asxp import returns, release


def test_month_key_roundtrip():
    k = returns.month_key(date(2024, 3, 15))
    assert returns.key_label(k) == "2024-03"
    assert returns.month_key(date(2024, 4, 1)) == k + 1


def test_monthly_returns_use_last_close_of_month():
    pts = [(date(2024, 1, 10), 90.0), (date(2024, 1, 31), 100.0), (date(2024, 2, 15), 95.0), (date(2024, 2, 29), 110.0)]
    r = returns.monthly_returns(pts)
    assert list(r.values()) == [pytest.approx(0.10)]
    assert returns.key_label(list(r)[0]) == "2024-02"


def test_relative_returns():
    sec, bench = {5: 0.10, 6: 0.0}, {5: 0.10}
    assert returns.relative_returns(sec, bench) == {5: pytest.approx(0.0)}


def test_pearson_edge_cases():
    assert returns.pearson([1, 2], [1, 2]) is None
    assert returns.pearson([1, 1, 1], [1, 2, 3]) is None
    assert returns.pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert returns.pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)


def test_lead_lag_finds_planted_one_month_lead():
    signal = {m: float((m * 7) % 5) for m in range(100, 160)}
    target = {m + 1: 2.0 * v for m, v in signal.items()}
    out = dict((k, c) for k, n, c in returns.lead_lag(signal, target, [1, 2, 3]))
    assert out[1] == pytest.approx(1.0)
    assert abs(out[3]) < 0.9


def test_lead_lag_rejects_zero_lag():
    with pytest.raises(ValueError):
        returns.lead_lag({1: 1.0}, {1: 1.0}, [0])


def test_known_changes_wait_for_release_lag():
    cfg = release.load_release_config()
    obs = [(date(2026, 9, 30), 4.0), (date(2026, 10, 31), 4.3)]
    out = returns.known_changes(obs, cfg, "ABS:LF:x")
    # Oct 31 + 25 days = Nov 25 -> known in November, not October
    assert list(out) == [returns.month_key(date(2026, 11, 25))]
    assert list(out.values()) == [pytest.approx(0.3)]


def test_rough_threshold():
    assert returns.rough_threshold(100) == pytest.approx(0.2)
    assert returns.rough_threshold(0) is None


def test_month_last_and_pct_changes():
    obs = [(date(2024, 1, 5), 1.0), (date(2024, 1, 30), 2.0), (date(2024, 2, 20), 3.0)]
    assert returns.month_last(obs) == [(date(2024, 1, 30), 2.0), (date(2024, 2, 20), 3.0)]
    cfg = release.load_release_config()
    out = returns.known_changes([(date(2026, 1, 31), 100.0), (date(2026, 2, 28), 110.0)], cfg, "RBA:I2:x", pct=True)
    assert list(out.values()) == [pytest.approx(0.10)]


def test_split_corr_separates_train_and_test():
    signal = {m: float(m % 7) for m in range(100, 200)}
    target = {m + 1: signal[m] for m in range(100, 200)}  # perfect lag-1 relationship
    ntr, ctr, nte, cte = returns.split_corr(signal, target, 1, 160)
    assert ntr + nte == 100 and ntr == 59 and nte == 41
    assert ctr == pytest.approx(1.0) and cte == pytest.approx(1.0)


def test_forward_returns_compound_and_need_full_window():
    monthly = {10: 0.10, 11: 0.10, 12: 0.0}
    f = returns.forward_returns(monthly, 2)
    assert f == {9: pytest.approx(0.21), 10: pytest.approx(0.10)}


def test_trailing_sum_windows():
    assert returns.trailing_sum({5: 1.0, 6: 2.0, 8: 4.0}, 3) == {5: 1.0, 6: 3.0, 8: 6.0}
    assert returns.trailing_sum({5: 1.0}, 1) == {5: 1.0}


def test_split_corr_forward_leaves_no_overlap():
    signal = {m: float(m % 5) for m in range(100, 160)}
    forward = {m: 2.0 * signal[m] for m in signal}
    ntr, ctr, nte, cte = returns.split_corr_forward(signal, forward, 3, 130)
    assert all(m + 3 < 130 for m in range(100, 100 + ntr))
    assert ntr == 27 and nte == 31 and ctr == pytest.approx(1.0) and cte == pytest.approx(1.0)


def test_fisher_diff_p():
    assert returns.fisher_diff_p(0.5, 100, 0.5, 100) == pytest.approx(1.0)
    assert returns.fisher_diff_p(0.6, 100, -0.2, 100) < 0.001
    assert returns.fisher_diff_p(None, 100, 0.1, 100) is None
    assert returns.fisher_diff_p(0.5, 3, 0.1, 50) is None


def test_rolling_corr_detects_a_regime_change():
    signal = {m: float((m * 3) % 7) for m in range(100, 220)}
    forward = {m: (signal[m] if m < 160 else -signal[m]) for m in signal}
    roll = dict(returns.rolling_corr(signal, forward, 36))
    assert roll[140] == pytest.approx(1.0) and roll[210] == pytest.approx(-1.0)
    assert roll[160] is not None and -1.0 < roll[160] < 1.0


def test_pair_pre_post_split():
    signal = {m: float(m % 4) for m in range(100, 140)}
    forward = {m: signal[m] for m in signal}
    n1, c1, n2, c2 = returns.pair_pre_post(signal, forward, 120)
    assert (n1, n2) == (20, 20) and c1 == pytest.approx(1.0) and c2 == pytest.approx(1.0)
