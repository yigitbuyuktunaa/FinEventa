"""Unit tests for fineventa_analysis.load.

All tests are network-free. They read the bundled CSV fixtures from disk
and verify the join logic of build_dataset.
"""

from __future__ import annotations

import pytest

from fineventa_analysis.load import (
    build_dataset,
    load_sample_extractions,
    load_sample_filings,
    load_sample_reactions,
)

# ---------------------------------------------------------------------------
# Loader smoke tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_load_sample_filings_returns_nonempty_dataframe() -> None:
    """load_sample_filings must return a non-empty DataFrame."""
    df = load_sample_filings()
    assert len(df) > 0


@pytest.mark.unit
def test_load_sample_filings_has_required_columns() -> None:
    """filings DataFrame must have the expected column set."""
    df = load_sample_filings()
    required = {"filing_id", "ticker", "source", "category", "event_subtype", "published_at"}
    assert required.issubset(set(df.columns))


@pytest.mark.unit
def test_load_sample_reactions_returns_nonempty_dataframe() -> None:
    """load_sample_reactions must return a non-empty DataFrame."""
    df = load_sample_reactions()
    assert len(df) > 0


@pytest.mark.unit
def test_load_sample_reactions_has_required_columns() -> None:
    """reactions DataFrame must have the expected column set."""
    df = load_sample_reactions()
    required = {"notification_id", "status", "abnormal_return_0_1", "abnormal_return_0_0"}
    assert required.issubset(set(df.columns))


@pytest.mark.unit
def test_load_sample_extractions_returns_nonempty_dataframe() -> None:
    """load_sample_extractions must return a non-empty DataFrame."""
    df = load_sample_extractions()
    assert len(df) > 0


@pytest.mark.unit
def test_load_sample_extractions_has_required_columns() -> None:
    """extractions DataFrame must have the expected column set."""
    df = load_sample_extractions()
    required = {"notification_id", "status", "extraction_type"}
    assert required.issubset(set(df.columns))


# ---------------------------------------------------------------------------
# build_dataset -- join correctness
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_build_dataset_row_count_matches_filings() -> None:
    """build_dataset must return the same number of rows as load_sample_filings."""
    filings = load_sample_filings()
    ds = build_dataset()
    assert len(ds) == len(filings)


@pytest.mark.unit
def test_build_dataset_has_key_columns() -> None:
    """The merged dataset must contain all expected columns."""
    ds = build_dataset()
    expected_cols = {
        "filing_id",
        "ticker",
        "source",
        "category",
        "published_at",
        "reaction_status",
        "abnormal_return_0_1",
        "abnormal_return_0_0",
        "extraction_type",
        "extraction_status",
        "amount_per_share",
    }
    assert expected_cols.issubset(set(ds.columns))


@pytest.mark.unit
def test_build_dataset_known_filing_has_correct_extraction_type() -> None:
    """Filing 11 (AAPL share buyback) must have extraction_type='buyback'."""
    ds = build_dataset()
    row = ds[ds["filing_id"] == 11].iloc[0]
    assert row["extraction_type"] == "buyback"


@pytest.mark.unit
def test_build_dataset_known_filing_has_correct_abnormal_return() -> None:
    """Filing 11 (AAPL share buyback) must have abnormal_return_0_1 == 0.021."""
    ds = build_dataset()
    row = ds[ds["filing_id"] == 11].iloc[0]
    assert abs(row["abnormal_return_0_1"] - 0.021) < 1e-9


@pytest.mark.unit
def test_build_dataset_dividend_filing_has_amount_per_share() -> None:
    """Filing 1 (AAPL dividend) must have amount_per_share == 0.24."""
    ds = build_dataset()
    row = ds[ds["filing_id"] == 1].iloc[0]
    assert abs(row["amount_per_share"] - 0.24) < 1e-9


@pytest.mark.unit
def test_build_dataset_kap_filings_have_unavailable_reactions() -> None:
    """KAP filings (36-40) should have reaction_status='unavailable' or NaN."""
    ds = build_dataset()
    kap_rows = ds[ds["source"] == "kap"]
    # All KAP rows in the fixture have status='unavailable'
    for _, row in kap_rows.iterrows():
        assert (
            row["reaction_status"] in ("unavailable", None) or str(row["reaction_status"]) == "nan"
        )
