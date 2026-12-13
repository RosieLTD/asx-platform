"""Monthly returns and lead-lag analysis (B-013). Pure functions, no database access."""
from datetime import date
from math import atanh, erfc, sqrt

from asxp import release


def month_key(d):
    return d.year * 12 + d.month - 1


def key_label(k):
    return f"{k // 12}-{k % 12 + 1:02d}"


def monthly_closes(points):
    """{month_key: last close in that month} from [(date, close)] sorted by date."""
    out = {}
    for d, c in points:
        out[month_key(d)] = c
    return out


def monthly_returns(points):
    closes = monthly_closes(points)
    return {k: closes[k] / closes[k - 1] - 1 for k in closes if k - 1 in closes and closes[k - 1]}


def relative_returns(sector, bench):
    """Sector return relative to the benchmark for months present in both."""
    return {k: (1 + r) / (1 + bench[k]) - 1 for k, r in sector.items() if k in bench}


def month_last(obs):
    """Collapse [(date, value)] to the last observation in each month (for daily series)."""
    last = {}
    for d, v in obs:
        last[month_key(d)] = (d, v)
    return [last[k] for k in sorted(last)]


def known_changes(obs, cfg, series_id, pct=False):
    """Change in a macro series, keyed by the month it first became publicly known.

    obs is [(period_end, value)] sorted. A value counts as known from period_end plus the
    conservative lag in config/release_calendar.yaml, so nothing leaks from the future.
    """
    out = {}
    prev = None
    for period_end, value in obs:
        avail = release.assumed_release(cfg, series_id, period_end)
        if avail is None:
            raise ValueError(f"No release rule for {series_id}")
        if prev is not None:
            if pct:
                if prev:
                    out[month_key(avail)] = value / prev - 1
            else:
                out[month_key(avail)] = value - prev
        prev = value
    return out


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = sqrt(sum((x - mx) ** 2 for x in xs))
    sy = sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def lead_lag(signal, target, lags):
    """Correlate a signal known in month m with the target's return in month m+k, for each k in lags.

    Returns [(lag, n_pairs, correlation_or_None)]. k >= 1 only: the signal is known at the end of month m.
    """
    out = []
    for k in lags:
        if k < 1:
            raise ValueError("lags must be at least 1 month so the signal is known before the return")
        keys = [m for m in signal if m + k in target]
        xs = [signal[m] for m in keys]
        ys = [target[m + k] for m in keys]
        out.append((k, len(keys), pearson(xs, ys)))
    return out


def rough_threshold(n):
    """Correlation size that is roughly 2 standard errors from zero (about 95 percent); weak guide only."""
    return 2 / sqrt(n) if n > 0 else None


def split_corr(signal, target, lag, split_key):
    """Correlation before and after a split month: (n_train, corr_train, n_test, corr_test).

    Pairs are assigned by the month the target return falls in, so no test-period return is used for training.
    """
    keys = [m for m in signal if m + lag in target]
    train = [m for m in keys if m + lag < split_key]
    test = [m for m in keys if m + lag >= split_key]
    out = []
    for group in (train, test):
        out.append(len(group))
        out.append(pearson([signal[m] for m in group], [target[m + lag] for m in group]))
    return out[0], out[1], out[2], out[3]


def trailing_sum(signal, window):
    """Sum of the signal over the last `window` months (missing months count as zero change)."""
    if window == 1:
        return dict(signal)
    return {m: sum(signal.get(m - i, 0.0) for i in range(window)) for m in signal}


def forward_returns(monthly, h):
    """{m: compounded return over months m+1 .. m+h}, only where all h months exist."""
    out = {}
    for m in monthly:
        base = m - 1
        if all(base + i in monthly for i in range(1, h + 1)):
            growth = 1.0
            for i in range(1, h + 1):
                growth *= 1 + monthly[base + i]
            out[base] = growth - 1
    return out


def split_corr_forward(signal, forward, h, split_key):
    """Train/test correlation of a signal with the h-month return that follows it.

    Training pairs must have their whole return window before the split; test pairs start at or after it.
    Returns (n_train, corr_train, n_test, corr_test).
    """
    train = [m for m in signal if m in forward and m + h < split_key]
    test = [m for m in signal if m in forward and m + 1 >= split_key]
    out = []
    for group in (train, test):
        out.append(len(group))
        out.append(pearson([signal[m] for m in group], [forward[m] for m in group]))
    return out[0], out[1], out[2], out[3]


def effective_bar(n, h):
    """Rough 2-sigma bar, shrinking n by h because h-month forward windows overlap."""
    return rough_threshold(max(n // h, 1))


def fisher_diff_p(r1, n1, r2, n2):
    """Two-sided p-value that two correlations differ (Fisher z test). None if not computable."""
    if r1 is None or r2 is None or n1 <= 3 or n2 <= 3 or abs(r1) >= 1 or abs(r2) >= 1:
        return None
    z = (atanh(r1) - atanh(r2)) / sqrt(1 / (n1 - 3) + 1 / (n2 - 3))
    return erfc(abs(z) / sqrt(2))


def rolling_corr(signal, forward, window, min_n=20):
    """[(end_month_key, corr)] using pairs whose signal month lies in the last `window` months."""
    keys = sorted(m for m in signal if m in forward)
    out = []
    for end in range(keys[0] + window - 1, keys[-1] + 1) if keys else []:
        grp = [m for m in keys if end - window < m <= end]
        if len(grp) >= min_n:
            c = pearson([signal[m] for m in grp], [forward[m] for m in grp])
            if c is not None:
                out.append((end, c))
    return out


def pair_pre_post(signal, forward, split_key):
    """(n_pre, corr_pre, n_post, corr_post) with no gap; descriptive, not a forecast test."""
    pre = [m for m in signal if m in forward and m < split_key]
    post = [m for m in signal if m in forward and m >= split_key]
    out = []
    for g in (pre, post):
        out.append(len(g))
        out.append(pearson([signal[m] for m in g], [forward[m] for m in g]))
    return out[0], out[1], out[2], out[3]
