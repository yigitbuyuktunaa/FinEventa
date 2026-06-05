"""Unit tests for Pydantic model parsing.

Tests cover: list envelope, detail envelope, extra fields ignored,
datetime parsing, enrichment None handling.
"""

from __future__ import annotations

import pytest

from fineventa.models import Enrichment, Filing, FilingDetail, Health, Pagination

# ---------------------------------------------------------------------------
# Sample fixtures
# ---------------------------------------------------------------------------

_FILING_DICT = {
    "id": 1,
    "kap_id": "KAP-001",
    "ticker": "AKBNK",
    "subject": "Material disclosure",
    "published_at": "2025-06-01T10:00:00Z",
    "enrichment_status": "done",
    "source": "kap",
    "filing_type": "bildirim",
    "external_id": "ext-001",
    "source_url": "https://kap.org.tr/tr/bildirim/1",
}

_FILING_DETAIL_DICT = {
    **_FILING_DICT,
    "content": "Full text content here.",
    "pdf_urls": ["https://kap.org.tr/tr/pdf/1.pdf"],
    "fetched_at": "2025-06-01T10:05:00Z",
    "enrichment": {
        "notification_id": 1,
        "summary_tr": "Ozet",
        "summary_en": "Summary",
        "sentiment_score": 0.75,
        "category": "material_event",
        "event_subtype": "acquisition",
        "importance": "high",
    },
}

_HEALTH_DICT = {
    "status": "ok",
    "checks": {"database": "ok", "redis": "ok"},
}


# ---------------------------------------------------------------------------
# Filing model
# ---------------------------------------------------------------------------


def test_filing_parses_from_dict() -> None:
    filing = Filing.model_validate(_FILING_DICT)
    assert filing.id == 1
    assert filing.ticker == "AKBNK"
    assert filing.source == "kap"


def test_filing_datetime_parsed() -> None:
    filing = Filing.model_validate(_FILING_DICT)
    assert filing.published_at.tzinfo is not None
    assert filing.published_at.year == 2025


def test_filing_extra_fields_ignored() -> None:
    """Unknown keys from future API versions must not raise."""
    data = {**_FILING_DICT, "future_field": "ignored", "another_new_field": 99}
    filing = Filing.model_validate(data)
    assert filing.id == 1
    assert not hasattr(filing, "future_field")


def test_filing_nullable_fields() -> None:
    minimal = {
        "id": 2,
        "published_at": "2025-01-01T00:00:00Z",
        "enrichment_status": "pending",
        "source": "sec_edgar",
        "external_id": "ext-002",
        "source_url": "https://sec.gov/cgi-bin/2",
    }
    filing = Filing.model_validate(minimal)
    assert filing.kap_id is None
    assert filing.ticker is None
    assert filing.subject is None
    assert filing.filing_type is None


# ---------------------------------------------------------------------------
# FilingDetail model
# ---------------------------------------------------------------------------


def test_filing_detail_parses_enrichment() -> None:
    detail = FilingDetail.model_validate(_FILING_DETAIL_DICT)
    assert detail.content == "Full text content here."
    assert detail.pdf_urls == ["https://kap.org.tr/tr/pdf/1.pdf"]
    assert detail.enrichment is not None
    assert detail.enrichment.sentiment_score == pytest.approx(0.75)
    assert detail.enrichment.summary_en == "Summary"


def test_filing_detail_enrichment_none() -> None:
    data = {**_FILING_DETAIL_DICT, "enrichment": None}
    detail = FilingDetail.model_validate(data)
    assert detail.enrichment is None


def test_filing_detail_fetched_at_parsed() -> None:
    detail = FilingDetail.model_validate(_FILING_DETAIL_DICT)
    assert detail.fetched_at.year == 2025


def test_filing_detail_extra_fields_ignored() -> None:
    data = {**_FILING_DETAIL_DICT, "mystery_field": "drop_me"}
    detail = FilingDetail.model_validate(data)
    assert not hasattr(detail, "mystery_field")


def test_filing_detail_pdf_urls_empty_list() -> None:
    data = {**_FILING_DETAIL_DICT, "pdf_urls": []}
    detail = FilingDetail.model_validate(data)
    assert detail.pdf_urls == []


# ---------------------------------------------------------------------------
# Enrichment model
# ---------------------------------------------------------------------------


def test_enrichment_all_nullable_fields_none() -> None:
    enrichment = Enrichment.model_validate(
        {
            "notification_id": 5,
            "summary_tr": None,
            "summary_en": None,
            "sentiment_score": None,
            "category": None,
            "event_subtype": None,
            "importance": None,
        }
    )
    assert enrichment.notification_id == 5
    assert enrichment.sentiment_score is None


# ---------------------------------------------------------------------------
# Pagination model
# ---------------------------------------------------------------------------


def test_pagination_parses() -> None:
    pag = Pagination.model_validate(
        {"total": 247, "limit": 50, "offset": 0, "next": "/v1/filings?offset=50"}
    )
    assert pag.total == 247
    assert pag.next == "/v1/filings?offset=50"


def test_pagination_next_nullable() -> None:
    pag = Pagination.model_validate({"total": 10, "limit": 50, "offset": 0, "next": None})
    assert pag.next is None


# ---------------------------------------------------------------------------
# Health model
# ---------------------------------------------------------------------------


def test_health_parses_with_extra_fields() -> None:
    health = Health.model_validate(_HEALTH_DICT)
    assert health.status == "ok"
    # extra="allow" means additional fields are stored on the model
    assert hasattr(health, "checks")
