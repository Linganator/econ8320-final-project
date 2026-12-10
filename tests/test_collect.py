"""Offline tests for collect.py: no API key or internet needed. Run with: pytest"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect  # noqa: E402

# A trimmed response in the shape the BLS API returns. Values are made up.
SAMPLE_RESPONSE = {
    "status": "REQUEST_SUCCEEDED",
    "message": [],
    "Results": {"series": [
        {"seriesID": "LNS14000000", "data": [
            {"year": "2025", "period": "M11", "value": "4.5", "footnotes": [{}]},
            {"year": "2025", "period": "M10", "value": "-",
             "footnotes": [{"text": "Data unavailable due to the 2025 lapse in appropriations"}]},
            {"year": "2025", "period": "M09", "value": "4.4", "footnotes": [{}]},
        ]},
        {"seriesID": "CUUR0000SA0", "data": [
            {"year": "2025", "period": "M13", "value": "320.0", "footnotes": [{}]},
            {"year": "2025", "period": "M12", "value": "321.5", "footnotes": [{}]},
        ]},
        {"seriesID": "PRS85006092", "data": [
            {"year": "2025", "period": "Q03", "value": "5.0", "footnotes": [{}]},
            {"year": "2025", "period": "Q01", "value": "-1.5", "footnotes": [{}]},
        ]},
    ]},
}


def test_period_codes():
    assert collect.period_to_date("2025", "M01") == pd.Timestamp("2025-01-01").date()
    assert collect.period_to_date("2025", "Q01") == pd.Timestamp("2025-03-01").date()
    assert collect.period_to_date("2025", "Q04") == pd.Timestamp("2025-12-01").date()
    assert collect.period_to_date("2025", "M13") is None  # annual average
    assert collect.period_to_date("2025", "Q05") is None
    assert collect.period_to_date("2025", "S01") is None  # semiannual


def test_parse_drops_missing_and_annual_rows():
    df = collect.parse_response(SAMPLE_RESPONSE)
    assert list(df.columns) == collect.COLUMNS
    # 2 unemployment months (Oct 2025 "-" dropped) + 1 CPI month (M13 dropped) + 2 quarters
    assert len(df) == 5
    assert pd.Timestamp("2025-10-01") not in set(df.loc[df.series_id == "LNS14000000", "date"])
    q = df[df.series_id == "PRS85006092"].set_index("date")["value"]
    assert q[pd.Timestamp("2025-09-01")] == 5.0
    assert df["value"].dtype == float


def test_merge_keeps_revised_value_and_is_idempotent(tmp_path):
    path = tmp_path / "bls_data.csv"
    first = collect.parse_response(SAMPLE_RESPONSE)
    first.to_csv(path, index=False, date_format="%Y-%m-%d")

    revised = first.copy()
    revised.loc[revised.series_id == "PRS85006092", "value"] = 4.9
    merged = collect.merge_with_existing(revised, path)

    assert len(merged) == len(first)  # no duplicate rows
    assert (merged.loc[merged.series_id == "PRS85006092", "value"] == 4.9).all()

    merged.to_csv(path, index=False, date_format="%Y-%m-%d")
    again = collect.merge_with_existing(revised, path)
    pd.testing.assert_frame_equal(merged, again)
