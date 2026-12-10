"""
US Labor Market Dashboard - Econ 8320 semester project.

Question: are workers' paychecks keeping up with prices and productivity?

The app only reads data/bls_data.csv. It never calls the BLS API: collect.py
refreshes the CSV through GitHub Actions, and each new commit redeploys the app.

Run locally with:   streamlit run app.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "data" / "bls_data.csv"
META_FILE = BASE_DIR / "data" / "metadata.json"

# Jobs report (Employment Situation) series
EMP = "CES0000000001"      # total nonfarm employment, thousands, SA
UNRATE = "LNS14000000"     # unemployment rate, %, SA
LFPR = "LNS11300000"       # labor force participation rate, %, SA
AHE = "CES0500000003"      # average hourly earnings, total private, $, SA
HOURS = "CES0500000002"    # average weekly hours, total private, SA
# Series from other BLS releases
CPI = "CUUR0000SA0"        # CPI-U all items, index, NSA
ECI = "CIU1010000000000A"  # ECI total compensation, 12-month % change, NSA
PROD = "PRS85006092"       # labor productivity, % change from prior quarter at annual rate, SA
MONTHLY = [EMP, UNRATE, LFPR, AHE, HOURS, CPI]
QUARTERLY = [ECI, PROD]

SHORT_NAMES = {
    EMP: "Total nonfarm employment (thousands)",
    UNRATE: "Unemployment rate (%)",
    LFPR: "Labor force participation rate (%)",
    AHE: "Average hourly earnings ($)",
    HOURS: "Average weekly hours",
    CPI: "CPI-U, all items (index)",
    ECI: "ECI total compensation (12-month % change)",
    PROD: "Labor productivity (% change from prior quarter, annual rate)",
}

ADJUSTMENT = {EMP: "Seasonally adjusted", UNRATE: "Seasonally adjusted", LFPR: "Seasonally adjusted",
              AHE: "Seasonally adjusted", HOURS: "Seasonally adjusted",
              CPI: "Not seasonally adjusted, 1982-84 = 100", ECI: "Not seasonally adjusted",
              PROD: "Seasonally adjusted"}
TABLE_FORMAT = {EMP: "{:,.0f}", UNRATE: "{:.1f}", LFPR: "{:.1f}", AHE: "{:.2f}", HOURS: "{:.1f}",
                CPI: "{:.3f}", ECI: "{:.1f}", PROD: "{:.1f}"}

WINDOW_START = pd.Timestamp("2024-01-01")  # first month shown; 2023 is kept for 12-month changes
SHUTDOWN_MONTHS = {pd.Timestamp("2025-10-01"), pd.Timestamp("2026-10-01")}

# Colors: a validated colorblind-safe categorical palette plus recessive chart ink.
BLUE, ORANGE, AQUA, RED = "#257de0", "#f47230", "#00b894", "#ec4647"
INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

@st.cache_data
def load_data(path: str, modified: float) -> pd.DataFrame:
    """Read the stored CSV. `modified` is the file's timestamp, so a new file refreshes the cache."""
    return pd.read_csv(path, parse_dates=["date"])


def pct_change(series: pd.Series, periods: int) -> pd.Series:
    """Percent change over `periods` rows. A missing value stays missing; nothing is filled in."""
    return (series / series.shift(periods) - 1) * 100


@st.cache_data
def build_tables(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reshape the tidy CSV into a monthly and a quarterly table and add the derived measures."""

    def wide(ids: list[str], freq: str) -> pd.DataFrame:
        df = raw[raw["series_id"].isin(ids)].pivot(index="date", columns="series_id", values="value")
        df = df.reindex(columns=ids)
        # Every period gets a row, so a month BLS never published (October 2025) is an
        # explicit gap and 12-month changes compare the right dates.
        return df.reindex(pd.date_range(df.index.min(), df.index.max(), freq=freq))

    m = wide(MONTHLY, "MS")
    m["payroll_change"] = m[EMP].diff()
    m["ahe_yoy"] = pct_change(m[AHE], 12)
    m["cpi_yoy"] = pct_change(m[CPI], 12)
    # Real wage growth: nominal growth deflated by inflation, (1 + w) / (1 + p) - 1.
    m["real_ahe_yoy"] = ((1 + m["ahe_yoy"] / 100) / (1 + m["cpi_yoy"] / 100) - 1) * 100

    q = wide(QUARTERLY, "3MS")
    # PRS85006092 is a quarter-over-quarter change at an annual rate. Undo the annualizing
    # for each quarter, then chain four quarters to get the change from a year earlier,
    # which is comparable with the ECI's 12-month change.
    quarter_factor = (1 + q[PROD] / 100) ** 0.25
    q["prod_4q"] = (quarter_factor.rolling(4).apply(np.prod, raw=True) - 1) * 100
    # Real compensation: deflate the ECI by CPI-U inflation for the quarter's last month,
    # the same month the ECI refers to (March, June, September, December).
    q["cpi_yoy"] = m["cpi_yoy"].reindex(q.index)
    q["real_eci"] = ((1 + q[ECI] / 100) / (1 + q["cpi_yoy"] / 100) - 1) * 100
    q["label"] = [f"Q{(d.month - 1) // 3 + 1} {d.year}" for d in q.index]
    return m, q


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def month_label(date: pd.Timestamp) -> str:
    return date.strftime("%b %Y")


def moved(pct: float) -> str:
    """'rose **3.0%**' or 'fell **0.7%**' for a sentence."""
    return f"{'rose' if pct >= 0 else 'fell'} **{abs(pct):.1f}%**"


def latest_two(series: pd.Series):
    """Latest and previous published values (skipping gaps) with their dates."""
    s = series.dropna()
    return s.index[-1], s.iloc[-1], s.index[-2], s.iloc[-2]


def metric_card(col, label: str, value: str, change: float, change_fmt: str, unit: str,
                prior: pd.Timestamp, help_text: str, *, inverse: bool = False,
                prefix: str = "") -> None:
    """A metric tile whose delta compares with the previous published period."""
    shown = format(abs(change), change_fmt)
    if float(shown.replace(",", "")) == 0:
        delta, color, arrow = f"No change vs {month_label(prior)}", "off", "off"
    else:
        # Streamlit colors the delta from its leading "-" or "+".
        sign = "-" if change < 0 else "+"
        delta = f"{sign}{prefix}{shown}{unit} vs {month_label(prior)}"
        color, arrow = ("inverse" if inverse else "normal"), "auto"
    col.metric(label, value, delta, delta_color=color, delta_arrow=arrow, border=True, help=help_text)


def gap_note(series: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> str:
    """A sentence naming any months inside the range that have no published value."""
    s = series.loc[start:end]
    if s.dropna().empty:
        return ""
    s = s.loc[s.first_valid_index():s.last_valid_index()]  # ignore months not released yet
    missing = list(s.index[s.isna()])
    if not missing:
        return ""
    months = " and ".join(month_label(d) for d in missing)
    if set(missing) <= SHUTDOWN_MONTHS:
        return (f" No value for {months}: BLS could not collect October 2025 data during the "
                "federal shutdown, so that month and any 12-month change built on it are missing.")
    return f" No value published for {months}."


def chart_header(title: str, subtitle: str) -> None:
    st.markdown(f"**{title}**")
    st.caption(subtitle)


# ---------------------------------------------------------------------------
# Charts (one y-axis per chart; series that need different scales get their own chart)
# ---------------------------------------------------------------------------

def style(fig: go.Figure, y_title: str, *, legend: bool = False, height: int = 320,
          y_suffix: str = "", hover_x: str | None = "%b %Y") -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=40 if legend else 12, b=8),
        font=dict(family=FONT, size=12, color=INK_2),
        plot_bgcolor="white",
        paper_bgcolor="white",
        hovermode="x unified",
        hoverlabel=dict(bgcolor="white", bordercolor=AXIS, font=dict(family=FONT, color=INK)),
        showlegend=legend,
        legend=dict(orientation="h", x=0, y=1.02, xanchor="left", yanchor="bottom", title=None),
        bargap=0.3,
    )
    fig.update_xaxes(showgrid=False, linecolor=AXIS, ticks="outside", tickcolor=AXIS,
                     automargin=True, showspikes=True, spikemode="across", spikesnap="cursor",
                     spikethickness=1, spikecolor=AXIS, spikedash="solid")
    if hover_x:
        fig.update_xaxes(hoverformat=hover_x)
    fig.update_yaxes(title=dict(text=y_title, font=dict(size=12), standoff=8), automargin=True,
                     gridcolor=GRID, zeroline=True, zerolinecolor=AXIS, zerolinewidth=1,
                     ticksuffix=y_suffix)
    return fig


def add_end_labels(fig: go.Figure, x, lines: list[tuple[str, pd.Series, str]], fmt: str) -> None:
    """Label each line at its last point (name and value), nudging labels apart so they don't overlap."""
    points = []
    for name, y, _ in lines:
        valid = y.dropna()
        if not valid.empty:
            points.append([name, x[y.index.get_loc(valid.index[-1])], valid.iloc[-1]])
    if not points:
        return
    values = pd.concat([y for _, y, _ in lines]).dropna()
    min_gap = (values.max() - values.min()) * 0.09 or 1
    points.sort(key=lambda p: p[2])
    placed = []
    for name, px, py in points:
        y_pos = py if not placed else max(py, placed[-1] + min_gap)
        placed.append(y_pos)
        fig.add_annotation(x=px, y=y_pos, text=f"{name} {format(py, fmt)}", showarrow=False,
                           xanchor="left", xshift=8, font=dict(size=12, color=INK))


def line_chart(x, lines: list[tuple[str, pd.Series, str]], y_title: str, *, hover: str,
               y_suffix: str = "", end_labels: bool = False, label_fmt: str = ".1f",
               markers: bool = False, hover_x: str | None = "%b %Y",
               y_format: str | None = None) -> go.Figure:
    fig = go.Figure()
    for name, y, color in lines:
        fig.add_trace(go.Scatter(
            x=x, y=y, name=name, mode="lines+markers" if markers else "lines",
            line=dict(color=color, width=2),
            marker=dict(size=8, color=color, line=dict(color="white", width=2)),
            connectgaps=False, hovertemplate=hover + "<extra>" + name + "</extra>"
            if len(lines) == 1 else hover,
        ))
    style(fig, y_title, legend=len(lines) > 1, y_suffix=y_suffix, hover_x=hover_x)
    if y_format:
        fig.update_yaxes(tickformat=y_format)
    if end_labels:
        add_end_labels(fig, list(x), lines, label_fmt)
        fig.update_layout(margin=dict(r=170))
        if hover_x:  # date axis: stop the labels from stretching the axis past the last month
            pad = pd.Timedelta(days=12)
            fig.update_xaxes(range=[x[0] - pad, x[-1] + pad])
    return fig


def signed_bar_chart(x, y: pd.Series, y_title: str, *, hover: str, y_suffix: str = "") -> go.Figure:
    """Bars about zero: blue above, red below."""
    colors = [RED if v < 0 else BLUE for v in y.fillna(0)]
    fig = go.Figure(go.Bar(x=x, y=y, marker=dict(color=colors, cornerradius=3),
                           hovertemplate=hover, name=""))
    return style(fig, y_title, y_suffix=y_suffix)


def show(fig: go.Figure) -> None:
    st.plotly_chart(fig, width="stretch", theme=None,
                    config={"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]})


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

st.set_page_config(page_title="Are paychecks keeping up? | US labor dashboard", layout="wide")

if not DATA_FILE.exists():
    st.error("No data yet. Run `python collect.py` (or the GitHub Actions workflow) to create "
             "data/bls_data.csv, then reload this page.")
    st.stop()

raw = load_data(str(DATA_FILE), DATA_FILE.stat().st_mtime)
monthly, quarterly = build_tables(raw)
meta = json.loads(META_FILE.read_text()) if META_FILE.exists() else {}

st.title("Are paychecks keeping up?")
st.caption("US labor market dashboard · Econ 8320 semester project · Data: U.S. Bureau of Labor Statistics")

# One-sentence answer from the latest month with both wages and prices.
d_real, real_now, _, _ = latest_two(monthly["real_ahe_yoy"])
wage_now, price_now = monthly.loc[d_real, "ahe_yoy"], monthly.loc[d_real, "cpi_yoy"]
st.markdown(
    f"In the 12 months to **{month_label(d_real)}**, average hourly earnings {moved(wage_now)} "
    f"and consumer prices {moved(price_now)}, so real hourly pay {moved(real_now)}."
)

# --- Headline metrics (always the latest release, whatever the date range) ---
cols = st.columns(5)

d, v, d0, v0 = latest_two(monthly[EMP])
metric_card(cols[0], f"Payrolls · {month_label(d)}", f"{v / 1000:,.1f}M", v - v0, ",.0f", "K jobs",
            d0, "Total nonfarm employment, seasonally adjusted (CES0000000001).")

d, v, d0, v0 = latest_two(monthly[UNRATE])
metric_card(cols[1], f"Unemployment · {month_label(d)}", f"{v:.1f}%", v - v0, ".1f", " pts",
            d0, "Unemployment rate, seasonally adjusted (LNS14000000).", inverse=True)

d, v, d0, v0 = latest_two(monthly[AHE])
metric_card(cols[2], f"Hourly earnings · {month_label(d)}", f"${v:.2f}", v - v0, ".2f", "",
            d0, "Average hourly earnings, all employees, total private, seasonally adjusted "
                "(CES0500000003).", prefix="$")

d, v, d0, v0 = latest_two(monthly["cpi_yoy"])
metric_card(cols[3], f"Inflation, 12-mo · {month_label(d)}", f"{v:.1f}%", v - v0, ".1f", " pts",
            d0, "12-month % change in CPI-U, all items (CUUR0000SA0). Compared year over year "
                "because the index is not seasonally adjusted.", inverse=True)

d, v, d0, v0 = latest_two(monthly["real_ahe_yoy"])
metric_card(cols[4], f"Real pay, 12-mo · {month_label(d)}", f"{v:+.1f}%", v - v0, ".1f", " pts",
            d0, "12-month growth in average hourly earnings, deflated by CPI-U inflation.")

# --- Date range: one control above everything it filters ---
months = list(monthly.index[monthly.index >= WINDOW_START])
start, end = st.select_slider("Date range for the charts", options=months,
                              value=(months[0], months[-1]), format_func=month_label)
m = monthly.loc[start:end]
q = quarterly.loc[start:end]

tab_labor, tab_wages, tab_prod, tab_data = st.tabs(
    ["Labor market", "Real wages", "Pay vs. productivity", "Explore the data"])

# --- Labor market ---
with tab_labor:
    left, right = st.columns(2)
    with left:
        chart_header("Total nonfarm employment", "Millions of jobs, seasonally adjusted.")
        show(line_chart(m.index, [("Employment", m[EMP] / 1000, BLUE)], "Millions",
                        hover="%{y:,.2f}M"))
    with right:
        chart_header("Unemployment rate",
                     "Percent of the labor force, seasonally adjusted." + gap_note(m[UNRATE], start, end))
        show(line_chart(m.index, [("Unemployment rate", m[UNRATE], BLUE)], "Percent",
                        hover="%{y:.1f}%", y_suffix="%"))

    chart_header("Monthly change in payroll employment",
                 "Thousands of jobs, change from the prior month. The two most recent months "
                 "are preliminary and are usually revised.")
    show(signed_bar_chart(m.index, m["payroll_change"], "Thousands of jobs", hover="%{y:+,.0f}K"))

    left, right = st.columns(2)
    with left:
        chart_header("Labor force participation rate",
                     "Percent of the population 16 and older working or looking for work, seasonally "
                     "adjusted." + gap_note(m[LFPR], start, end))
        show(line_chart(m.index, [("Participation rate", m[LFPR], BLUE)], "Percent",
                        hover="%{y:.1f}%", y_suffix="%"))
    with right:
        chart_header("Average weekly hours",
                     "All employees, total private, seasonally adjusted. Fewer hours shrink weekly "
                     "paychecks even when hourly pay holds steady.")
        show(line_chart(m.index, [("Weekly hours", m[HOURS], BLUE)], "Hours",
                        hover="%{y:.1f} hours"))

# --- Real wages ---
with tab_wages:
    both = m[[AHE, CPI]].dropna()
    if len(both) < 2:
        st.info("Pick a date range with at least two months of wage and price data to compare them.")
    else:
        base = both.index[0]  # first month in range with both series published
        indexed = m[[AHE, CPI]] / both.loc[base] * 100
        chart_header(
            "Hourly earnings vs. consumer prices",
            f"Index, {month_label(base)} = 100. Earnings are seasonally adjusted and CPI-U is not, "
            "so small month-to-month wiggles in the price line are partly seasonal."
            + gap_note(m[CPI], start, end))
        show(line_chart(m.index, [("Hourly earnings", indexed[AHE], BLUE),
                                  ("Consumer prices", indexed[CPI], ORANGE)],
                        f"Index ({month_label(base)} = 100)", hover="%{y:.1f}", end_labels=True))

    chart_header(
        "Real average hourly earnings, change from a year earlier",
        "Percent. Above zero, pay grew faster than prices; below zero, prices grew faster. "
        "Nominal earnings growth deflated by CPI-U inflation." + gap_note(m["real_ahe_yoy"], start, end))
    show(signed_bar_chart(m.index, m["real_ahe_yoy"], "Percent", hover="%{y:+.1f}%", y_suffix="%"))

    with st.expander("Table: wage and price growth"):
        table = m[["ahe_yoy", "cpi_yoy", "real_ahe_yoy"]].dropna(how="all").iloc[::-1].copy()
        table.index = [month_label(i) for i in table.index]
        table.columns = ["Hourly earnings, 12-mo %", "CPI-U, 12-mo %", "Real hourly earnings, 12-mo %"]
        st.dataframe(table.style.format("{:.1f}", na_rep="–"), width="stretch")

# --- Pay vs. productivity ---
with tab_prod:
    chart_header(
        "Compensation growth vs. productivity growth",
        "Percent change from the same quarter a year earlier. Real compensation is the Employment "
        "Cost Index deflated by CPI-U inflation for the quarter's last month.")
    if q[["prod_4q", "real_eci"]].dropna(how="all").empty:
        st.info("No complete quarters in this date range. Widen the range to see this chart.")
    else:
        show(line_chart(q["label"], [("Productivity", q["prod_4q"], BLUE),
                                     ("Real compensation", q["real_eci"], ORANGE),
                                     ("Nominal compensation", q[ECI], AQUA)],
                        "Percent", hover="%{y:+.1f}%", y_suffix="%", end_labels=True,
                        label_fmt="+.1f", markers=True, hover_x=None))
        last = q.dropna(subset=["prod_4q", "real_eci"])
        if not last.empty:
            row = last.iloc[-1]
            gap = row["real_eci"] - row["prod_4q"]
            direction = "faster" if gap >= 0 else "slower"
            st.markdown(
                f"In **{row['label']}**, real compensation {moved(row['real_eci'])} from a year earlier "
                f"and productivity {moved(row['prod_4q'])}: pay grew {abs(gap):.1f} points "
                f"{direction} than output per hour.")

    with st.expander("How these are calculated"):
        st.markdown(
            "BLS publishes productivity (PRS85006092) as a quarter-over-quarter change at an "
            "**annual rate**, so it is not comparable with the ECI's 12-month change as published. "
            "The dashboard converts each quarter back to a plain quarterly change and chains the "
            "last four quarters:")
        st.latex(r"g^{4q}_t = \left[\prod_{i=0}^{3}\left(1 + \frac{r_{t-i}}{100}\right)^{1/4} - 1\right]\times 100")
        st.markdown("Real compensation deflates the ECI's 12-month change by CPI-U inflation over "
                    "the same 12 months:")
        st.latex(r"\text{real}_t = \left[\frac{1 + \text{ECI}_t/100}{1 + \pi_t/100} - 1\right]\times 100")
        st.caption("Published productivity rates are rounded to one decimal, so the four-quarter figure "
                   "can differ from BLS's own four-quarter number by about 0.1 point.")

    with st.expander("Table: quarterly figures"):
        qt = q[["label", "prod_4q", ECI, "cpi_yoy", "real_eci", PROD]].dropna(
            subset=["prod_4q", ECI, PROD], how="all").iloc[::-1].set_index("label")
        qt.index.name = None
        qt.columns = ["Productivity, 4-qtr %", "Nominal ECI, 12-mo %", "CPI-U, 12-mo %",
                      "Real ECI, 12-mo %", "Productivity, qtr % (annual rate)"]
        st.dataframe(qt.style.format("{:+.1f}", na_rep="–"), width="stretch")

# --- Explore the data ---
with tab_data:
    picked = st.multiselect("Series", options=list(SHORT_NAMES), default=[EMP, UNRATE, AHE, CPI],
                            format_func=SHORT_NAMES.get)
    st.caption("Each series gets its own chart because their units differ. Quarterly series are dated "
               "to the last month of the quarter.")
    grid = st.columns(2)
    for i, sid in enumerate(picked):
        s = (q if sid in QUARTERLY else m)[sid]
        with grid[i % 2]:
            chart_header(SHORT_NAMES[sid], f"{ADJUSTMENT[sid]} · BLS series {sid}")
            show(line_chart(s.index, [(SHORT_NAMES[sid], s, BLUE)], "", hover="%{y:,}",
                            markers=sid in QUARTERLY, y_format=","))

    rows = raw[raw["series_id"].isin(picked) & raw["date"].between(start, end)]
    if not rows.empty:
        st.markdown("**Data table**")
        wide = rows.pivot(index="date", columns="series_id", values="value").reindex(columns=picked)
        wide = wide.iloc[::-1]
        wide.index = wide.index.strftime("%Y-%m")
        wide.index.name = "Month"
        formats = {SHORT_NAMES[c]: TABLE_FORMAT[c] for c in wide.columns}
        wide.columns = [SHORT_NAMES[c] for c in wide.columns]
        st.dataframe(wide.style.format(formats, na_rep="–"), width="stretch")
        st.download_button("Download these rows (CSV)",
                           rows.to_csv(index=False, date_format="%Y-%m-%d").encode("utf-8"),
                           file_name="bls_labor_data.csv", mime="text/csv")

st.divider()
checked = meta.get("last_checked_utc", "unknown")
st.caption(f"Source: U.S. Bureau of Labor Statistics, Public Data API. Data last checked {checked} UTC; "
           "the dataset refreshes monthly through GitHub Actions. SA = seasonally adjusted, "
           "NSA = not seasonally adjusted.")
