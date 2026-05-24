"""Unit tests for the SEC EDGAR filing URL builder.

Tests the build_sec_filing_url() module-level function and the
source_url computed field in KapNotificationResponseSchema for SEC rows.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC

import pytest

from app.services.sources.sec_edgar import build_sec_filing_url

# ---------------------------------------------------------------------------
# build_sec_filing_url -- URL construction
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_build_sec_filing_url_returns_correct_archive_url() -> None:
    # Arrange
    accession = "0000320193-26-000123"

    # Act
    url = build_sec_filing_url(accession)

    # Assert -- CIK stripped of leading zeros, accession dashes removed in path
    assert url == (
        "https://www.sec.gov/Archives/edgar/data/320193/"
        "000032019326000123/0000320193-26-000123-index.htm"
    )


@pytest.mark.unit
def test_build_sec_filing_url_strips_leading_zeros_from_cik() -> None:
    # Arrange -- 10-digit CIK with many leading zeros
    accession = "0000005513-26-000053"  # Unum Group (CIK 5513)

    # Act
    url = build_sec_filing_url(accession)

    # Assert -- CIK in path is integer-form (leading zeros stripped)
    assert "/edgar/data/5513/" in url
    assert "000000551326000053" in url


@pytest.mark.unit
def test_build_sec_filing_url_removes_dashes_from_accession_in_directory_path() -> None:
    # Arrange
    accession = "0001045810-26-000654"

    # Act
    url = build_sec_filing_url(accession)

    # Assert -- directory segment has no dashes; filename segment has dashes
    assert "/000104581026000654/" in url
    assert "0001045810-26-000654-index.htm" in url


@pytest.mark.unit
def test_build_sec_filing_url_returns_empty_string_for_malformed_accession() -> None:
    # Arrange -- various malformed inputs
    malformed = [
        "",
        "not-an-accession",
        "0000320193",
        "0000320193-26",
        "0000320193-26-12345",  # seq only 5 digits, not 6
        "320193-26-000123",  # CIK not zero-padded to 10 digits
    ]

    # Act / Assert
    for bad in malformed:
        assert build_sec_filing_url(bad) == "", f"Expected '' for input {bad!r}"


# ---------------------------------------------------------------------------
# source_url computed field -- schema-level
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_filing_response_schema_source_url_returns_edgar_url_for_sec_edgar_source() -> None:
    """FilingResponseSchema.source_url builds correct EDGAR URL for SEC rows."""
    from datetime import datetime

    from app.schemas.kap import FilingResponseSchema

    schema = FilingResponseSchema(
        id=1,
        kap_id=None,
        ticker="AAPL",
        subject="8-K - Apple Inc. (0000320193) (Filer)",
        published_at=datetime(2026, 5, 22, 17, 30, 15, tzinfo=UTC),
        enrichment_status="pending",
        source="sec_edgar",
        filing_type="8-K",
        external_id="0000320193-26-000123",
    )

    assert schema.source_url == (
        "https://www.sec.gov/Archives/edgar/data/320193/"
        "000032019326000123/0000320193-26-000123-index.htm"
    )


@pytest.mark.unit
def test_filing_response_schema_source_url_returns_kap_url_for_kap_source() -> None:
    """FilingResponseSchema.source_url returns KAP bildirim URL for kap rows."""
    from datetime import datetime

    from app.schemas.kap import FilingResponseSchema

    schema = FilingResponseSchema(
        id=2,
        kap_id="736584",
        ticker="AKBNK",
        subject="Önemli Bildirim",
        published_at=datetime(2026, 5, 10, 9, 0, 0, tzinfo=UTC),
        enrichment_status="done",
        source="kap",
        filing_type=None,
        external_id="736584",
    )

    assert schema.source_url == "https://www.kap.org.tr/tr/Bildirim/736584"


@pytest.mark.unit
def test_filing_response_schema_source_url_returns_empty_for_unknown_source() -> None:
    """FilingResponseSchema.source_url returns '' for sources without URL pattern."""
    from datetime import datetime

    from app.schemas.kap import FilingResponseSchema

    schema = FilingResponseSchema(
        id=3,
        kap_id=None,
        ticker=None,
        subject="Macro indicator",
        published_at=datetime(2026, 5, 1, 0, 0, 0, tzinfo=UTC),
        enrichment_status="pending",
        source="tcmb_evds",
        filing_type=None,
        external_id="TP.FG.J0",
    )

    assert schema.source_url == ""
