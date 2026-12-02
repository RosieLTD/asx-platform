"""Private dashboard (Streamlit). Start it with:  asxp dashboard"""
from datetime import date, timedelta

import duckdb
import pandas as pd
import streamlit as st

from asxp import dashboard_data as dd

ALL_SECTORS_START = date(2013, 7, 26)  # sector data is weekly before this date, daily from here

st.set_page_config(page_title="ASX sectors and the economy", layout="wide")


@st.cache_resource
def get_con():
    return duckdb.connect("data/asx.duckdb", read_only=True)


@st.cache_data(ttl=600)
def all_prices(_con):
    ids = [i for i, _ in dd.load_instruments(_con)]
    return dd.load_prices(_con, ids, date(1990, 1, 1))


def to_frame(series, labels):
    cols = {labels[i]: pd.Series([v for _, v in pts], index=pd.to_datetime([d for d, _ in pts]))
            for i, pts in series.items() if pts}
    return pd.DataFrame(cols).sort_index()


def pct(x):
    return "n/a" if x is None else f"{x * 100:+.1f}%"


con = get_con()
instruments = dd.load_instruments(con)
labels = dict(instruments)
sector_ids = [i for i, _ in instruments if i != "AXJO"]
prices = all_prices(con)
last_day = max(p[-1][0] for p in prices.values() if p)

st.title("ASX sectors and the economy")
st.caption(f"Private research dashboard. Prices to {last_day:%d %b %Y}. "
           "Price indices only (no dividends). Not financial advice.")

with st.sidebar:
    st.header("Controls")
    periods = {"1 year": 365, "3 years": 3 * 365, "5 years": 5 * 365, "10 years": 10 * 365,
               "Since July 2013 (all sectors, daily data)": None}
    choice = st.selectbox("Period", list(periods), index=1)
    days = periods[choice]
    start = ALL_SECTORS_START if days is None else max(ALL_SECTORS_START, last_day - timedelta(days=days))
    picked = st.multiselect("Sectors", sector_ids, default=sector_ids, format_func=labels.get)
    mode = st.radio("Show", ["Rebased to 100", "Relative to ASX 200"])
    macro_label = st.selectbox("Macro overlay", list(dd.MACRO_CHOICES))

# ---- sector chart
window = {i: [(d, c) for d, c in prices[i] if d >= start] for i in ["AXJO"] + picked}
rebased = {i: dd.rebase(p) for i, p in window.items() if p}
if mode == "Relative to ASX 200":
    bench = dict(rebased["AXJO"])
    series = {i: dd.relative(p, bench) for i, p in rebased.items() if i != "AXJO"}
    st.subheader(f"Sector performance relative to the ASX 200 (start = 100), from {start:%d %b %Y}")
else:
    series = rebased
    st.subheader(f"Sector price indices rebased to 100 at {start:%d %b %Y}")
if series:
    st.line_chart(to_frame(series, labels), height=420)
else:
    st.info("Pick at least one sector in the sidebar.")

# ---- performance table
bench12 = dd.period_return(prices["AXJO"], 365)
table = []
for i in ["AXJO"] + picked:
    p = prices[i]
    r1, r3, r12 = (dd.period_return(p, n) for n in (30, 91, 365))
    since = dd.period_return(p, (last_day - start).days)
    vs = None if (r12 is None or bench12 is None) else (r12 - bench12) * 100
    table.append((-9 if r3 is None else r3, {
        "Index": labels[i], "1 month": pct(r1), "3 months": pct(r3), "12 months": pct(r12),
        "12m vs ASX 200 (pts)": "n/a" if vs is None else f"{vs:+.1f}",
        f"Since {start:%b %Y}": pct(since)}))
table.sort(key=lambda t: t[0], reverse=True)
st.subheader("Price performance (sorted by 3 months)")
st.dataframe(pd.DataFrame([row for _, row in table]), hide_index=True, width='stretch')

# ---- macro overlay
st.subheader(f"Macro overlay: {macro_label}")
pts = dd.load_series(con, dd.MACRO_CHOICES[macro_label], start)
if pts:
    st.line_chart(pd.DataFrame({"value": [v for _, v in pts]}, index=pd.to_datetime([d for d, _ in pts])),
                  height=260)
    st.caption(f"Latest: {pts[-1][1]:.4g} for the period ending {pts[-1][0]:%d %b %Y}.")
else:
    st.info("No data for this series in the selected period.")

st.divider()
st.caption("Sources: Yahoo Finance (prototype price source, personal use only), Reserve Bank of Australia, "
           "Australian Bureau of Statistics. ABS history shows revised values, so it is not a record of what was known "
           "at the time. Keep this dashboard private.")
