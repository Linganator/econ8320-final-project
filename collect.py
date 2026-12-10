"""
Collect US labor-market data from the BLS Public Data API and store it in a
tidy CSV (data/bls_data.csv) with columns: date, series_id, series_name, value.

Run it locally with:   python collect.py
GitHub Actions runs it every month (see .github/workflows/update_data.yml).

The API key is read from the BLS_API_KEY environment variable. In GitHub
Actions it comes from a repository secret, so the key never appears in code.
Without a key the script falls back to the unregistered API (v1), which allows
25 requests a day and 10 years per request.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

import pandas as pd
import requests

API_URL_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"  # with a key
API_URL_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"  # without a key

# BLS series ID -> readable name. Units are in the name so the CSV explains itself.
SERIES = {
    # From the monthly Employment Situation (jobs) report
    "CES0000000001": "Total nonfarm employment (thousands, SA)",
    "LNS14000000": "Unemployment rate (%, SA)",
    "LNS11300000": "Labor force participation rate (%, SA)",
    "CES0500000003": "Average hourly earnings, total private ($, SA)",
    "CES0500000002": "Average weekly hours, total private (hours, SA)",
    # From other BLS releases: CPI, Employment Cost Index, Productivity and Costs
    "CUUR0000SA0": "CPI-U, all items (index 1982-84=100, NSA)",
    "CIU1010000000000A": "ECI total compensation, civilian workers (12-month % change, NSA)",
    "PRS85006092": "Nonfarm business labor productivity (% change from prior quarter, annual rate, SA)",
}

# The dashboard starts in January 2024. Pulling 2023 as well lets it compute
# 12-month changes (wage growth, inflation) from the very first month shown.
START_YEAR = 2023

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_FILE = DATA_DIR / "bls_data.csv"
META_FILE = DATA_DIR / "metadata.json"
COLUMNS = ["date", "series_id", "series_name", "value"]


def request_bls(series_ids, start_year, end_year, api_key=None, retries=3):
    """Send one request to the BLS API and return the parsed JSON response."""
    payload = {
        "seriesid": list(series_ids),
        "startyear": str(start_year),
        "endyear": str(end_year),
    }
    url = API_URL_V1
    if api_key:
        payload["registrationkey"] = api_key
        url = API_URL_V2

    last_error = None
    for attempt in range(1, retries + 1):
        try:
            response = requests.post(url, json=payload, timeout=60)
            response.raise_for_status()
            body = response.json()
        except (requests.RequestException, ValueError) as err:
            last_error = err
            print(f"Attempt {attempt} of {retries} failed: {err}")
            time.sleep(5 * attempt)
            continue

        if body.get("status") != "REQUEST_SUCCEEDED":
            hint = ""
            if not api_key and "threshold" in str(body.get("message")).lower():
                hint = (" Requests without a key share a daily limit per IP address, and cloud "
                        "machines such as GitHub Actions runners share addresses with other users. "
                        "Set BLS_API_KEY to use your own limit.")
            raise RuntimeError(f"BLS API returned {body.get('status')}: {body.get('message')}{hint}")
        for note in body.get("message", []):
            print(f"BLS note: {note}")
        return body

    raise RuntimeError(f"BLS API request failed after {retries} attempts: {last_error}")


def period_to_date(year, period):
    """
    Convert a BLS year + period code to a date.

    Monthly codes M01-M12 become the first day of that month.
    Quarterly codes Q01-Q04 become the first day of the quarter's last month
    (Q01 -> March 1), so quarterly values line up with the monthly CPI for
    the month the quarter ends. Anything else (M13 annual averages, Q05,
    semiannual S01/S02) returns None and is skipped.
    """
    kind, number = period[:1], period[1:]
    if not number.isdigit():
        return None
    n = int(number)
    if kind == "M" and 1 <= n <= 12:
        return dt.date(int(year), n, 1)
    if kind == "Q" and 1 <= n <= 4:
        return dt.date(int(year), 3 * n, 1)
    return None


def parse_response(body):
    """Turn a BLS API response into a tidy DataFrame with one row per observation."""
    rows = []
    for series in body["Results"]["series"]:
        series_id = series["seriesID"]
        for obs in series.get("data", []):
            date = period_to_date(obs["year"], obs["period"])
            if date is None:
                continue
            rows.append({
                "date": date,
                "series_id": series_id,
                "series_name": SERIES.get(series_id, series_id),
                "value": obs["value"],
            })

    df = pd.DataFrame(rows, columns=COLUMNS)

    # BLS marks observations it never published with "-". October 2025 is the
    # main case: CPI and household-survey data (the unemployment rate) were not
    # collected during the federal government shutdown. Those become NaN here
    # and are dropped, so the CSV holds only real values.
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    for row in df[df["value"].isna()].itertuples():
        print(f"No value published: {row.series_id} {row.date:%Y-%m}")
    df = df.dropna(subset=["value"])

    df["date"] = pd.to_datetime(df["date"])
    return df.reset_index(drop=True)


def fetch_all(series_ids, start_year, end_year, api_key=None):
    """Request every series, splitting the years into chunks the API allows."""
    max_years = 20 if api_key else 10
    frames = []
    for chunk_start in range(start_year, end_year + 1, max_years):
        chunk_end = min(chunk_start + max_years - 1, end_year)
        print(f"Requesting {len(series_ids)} series for {chunk_start}-{chunk_end}")
        body = request_bls(series_ids, chunk_start, chunk_end, api_key)
        frames.append(parse_response(body))
    return pd.concat(frames, ignore_index=True)


def merge_with_existing(new, path):
    """
    Append new rows to the stored CSV and drop duplicates.

    When the same series and date appear twice, the newest pull wins, so BLS
    revisions replace older values. Rerunning the script is always safe.
    """
    if path.exists():
        old = pd.read_csv(path, parse_dates=["date"])
        combined = pd.concat([old, new], ignore_index=True)
    else:
        combined = new.copy()

    combined = combined.drop_duplicates(subset=["date", "series_id"], keep="last")
    combined = combined[combined["series_id"].isin(SERIES)].copy()
    combined["series_name"] = combined["series_id"].map(SERIES)
    combined = combined.sort_values(["series_id", "date"]).reset_index(drop=True)
    return combined[COLUMNS]


def main():
    api_key = os.environ.get("BLS_API_KEY", "").strip() or None
    if api_key is None:
        print("BLS_API_KEY is not set: using the unregistered API (25 requests a day).")

    end_year = dt.date.today().year
    new = fetch_all(list(SERIES), START_YEAR, end_year, api_key)
    combined = merge_with_existing(new, DATA_FILE)

    missing = [sid for sid in SERIES if sid not in set(combined["series_id"])]
    if missing:
        raise SystemExit(f"No data for {', '.join(missing)}. Check the series IDs.")

    DATA_DIR.mkdir(exist_ok=True)
    combined.to_csv(DATA_FILE, index=False, date_format="%Y-%m-%d", float_format="%.10g")
    META_FILE.write_text(json.dumps({
        "last_checked_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
        "source": "U.S. Bureau of Labor Statistics, Public Data API",
        "start_year": START_YEAR,
    }, indent=2) + "\n")

    summary = combined.groupby("series_id")["date"].agg(["count", "min", "max"])
    print(f"\nSaved {len(combined)} rows to {DATA_FILE.relative_to(DATA_FILE.parent.parent)}")
    for series_id, row in summary.iterrows():
        print(f"  {series_id:<18} {row['count']:>3} rows  {row['min']:%Y-%m} to {row['max']:%Y-%m}")


if __name__ == "__main__":
    main()
