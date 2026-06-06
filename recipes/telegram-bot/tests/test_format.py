"""Unit tests for fineventa_telegram_bot.format.

All tests are network-free. They exercise the pure format_filing function.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fineventa.models import Filing

from fineventa_telegram_bot.format import format_filing

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_DT = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def _make_filing(**overrides: object) -> Filing:
    """Build a minimal Filing with sensible defaults, applying overrides."""
    defaults: dict[str, object] = {
        "id": 1,
        "kap_id": "kap-001",
        "ticker": "AKBNK",
        "subject": "Annual report",
        "published_at": _BASE_DT,
        "enrichment_status": "done",
        "source": "kap",
        "filing_type": "periodic",
        "external_id": "ext-001",
        "source_url": "https://kap.org.tr/filing/123",
    }
    defaults.update(overrides)
    return Filing.model_validate(defaults)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_format_includes_source_url_link_when_present() -> None:
    """When source_url is set the output contains an HTML anchor tag."""
    filing = _make_filing(source_url="https://kap.org.tr/filing/123")
    result = format_filing(filing)
    assert '<a href="https://kap.org.tr/filing/123">View filing</a>' in result


@pytest.mark.unit
def test_format_omits_link_when_source_url_is_empty() -> None:
    """When source_url is an empty string no anchor tag is rendered."""
    filing = _make_filing(source_url="")
    result = format_filing(filing)
    assert "<a href=" not in result
    assert "View filing" not in result


@pytest.mark.unit
def test_format_html_escapes_subject_with_angle_brackets() -> None:
    """A subject containing < and > must be escaped so it is valid HTML."""
    filing = _make_filing(subject="Net profit > 1B & <record> year")
    result = format_filing(filing)
    # The raw characters must not appear unescaped.
    assert "Net profit > 1B" not in result
    assert "Net profit &gt; 1B &amp; &lt;record&gt; year" in result


@pytest.mark.unit
def test_format_html_escapes_subject_with_ampersand() -> None:
    """A subject containing & must be escaped to &amp;."""
    filing = _make_filing(subject="Q1 & Q2 results")
    result = format_filing(filing)
    assert "&amp;" in result
    # Raw ampersand must not appear outside of HTML entities.
    # Strip all entities and check the literal & is gone.
    stripped = result.replace("&amp;", "").replace("&lt;", "").replace("&gt;", "")
    assert "&" not in stripped


@pytest.mark.unit
def test_format_uses_ticker_as_header_label_when_present() -> None:
    """When ticker is set it is used as the bold header label."""
    filing = _make_filing(ticker="EREGL")
    result = format_filing(filing)
    assert "<b>EREGL</b>" in result


@pytest.mark.unit
def test_format_falls_back_to_source_when_ticker_is_none() -> None:
    """When ticker is None the source name is used as the header label."""
    filing = _make_filing(ticker=None)
    result = format_filing(filing)
    assert "<b>kap</b>" in result


@pytest.mark.unit
def test_format_includes_published_at_utc() -> None:
    """Published timestamp is rendered in UTC."""
    filing = _make_filing(published_at=_BASE_DT)
    result = format_filing(filing)
    assert "2026-06-01 12:00 UTC" in result


@pytest.mark.unit
def test_format_includes_enrichment_status() -> None:
    """The enrichment_status field is present in the output."""
    filing = _make_filing(enrichment_status="pending")
    result = format_filing(filing)
    assert "pending" in result


@pytest.mark.unit
def test_format_no_subject_placeholder() -> None:
    """When subject is None the placeholder is shown, HTML-escaped."""
    filing = _make_filing(subject=None)
    result = format_filing(filing)
    assert "(no subject)" in result
