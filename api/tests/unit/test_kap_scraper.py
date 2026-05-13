"""Unit tests for KapScraper.

All tests run in fixture mode -- no HTTP calls are made.
The repository is replaced with an AsyncMock so no database is required.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.db.repositories.kap import KapNotificationRepository
from app.services.kap_scraper import (
    FIXTURE_HTML_NAME,
    KapScraper,
    ParsedNotification,
    ScraperRunResult,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_scraper(
    fixture_dir: Path,
    repo: KapNotificationRepository | None = None,
) -> KapScraper:
    """Return a KapScraper wired for fixture mode with an optional mock repo."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    if repo is None:
        repo = AsyncMock(spec=KapNotificationRepository)
    return KapScraper(mock_client, repo, fixture_dir=fixture_dir)


def _make_notification(kap_id: str = "900001", ticker: str = "AKBNK") -> ParsedNotification:
    """Return a minimal ParsedNotification for use in upsert tests."""
    return ParsedNotification(
        kap_id=kap_id,
        ticker=ticker,
        subject="Test subject",
        content="Test content",
        raw_html=None,
        pdf_urls=[],
        published_at=datetime(2026, 5, 9, 6, 45, 32, tzinfo=UTC),
    )


# ---------------------------------------------------------------------------
# fetch_latest -- fixture loading
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_returns_dict_when_json_fixture_exists(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    raw = await scraper.fetch_latest()

    # Assert
    assert isinstance(raw, dict)
    assert "notifications" in raw


@pytest.mark.unit
async def test_fetch_latest_returns_string_when_only_html_fixture_exists(
    tmp_path: Path,
) -> None:
    # Arrange -- fixture dir with only an HTML file (no JSON)
    html_path = tmp_path / FIXTURE_HTML_NAME
    html_path.write_text("<html><body>test</body></html>", encoding="utf-8")
    scraper = _make_scraper(tmp_path)

    # Act
    raw = await scraper.fetch_latest()

    # Assert
    assert isinstance(raw, str)
    assert "test" in raw


@pytest.mark.unit
async def test_fetch_latest_raises_file_not_found_when_fixture_dir_is_empty(
    tmp_path: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(tmp_path)

    # Act / Assert
    with pytest.raises(FileNotFoundError, match="No fixture file found"):
        await scraper.fetch_latest()


# ---------------------------------------------------------------------------
# parse_notification_list -- HTML path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_html_returns_notifications_when_table_has_rows(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    html_content = (kap_fixture_dir / FIXTURE_HTML_NAME).read_text(encoding="utf-8")

    # Act
    notifications = scraper._parse_html(html_content, limit=50)

    # Assert
    assert len(notifications) > 0
    first = notifications[0]
    assert first.kap_id
    assert first.published_at.tzinfo is not None  # must be timezone-aware


@pytest.mark.unit
async def test_parse_html_returns_empty_list_when_no_rows(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    empty_html = """
    <html><body>
      <table>
        <thead>
          <tr>
            <th>checkbox</th><th>#</th><th>Tarih</th><th>Kod</th>
            <th>Sirket</th><th>Tip</th><th>Konu</th><th>Ozet</th>
          </tr>
        </thead>
        <tbody>
          <tr><td colspan="12">Bildirim bulunamadi</td></tr>
        </tbody>
      </table>
    </body></html>
    """
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_html(empty_html, limit=50)

    # Assert
    assert notifications == []


@pytest.mark.unit
async def test_parse_html_returns_empty_list_when_no_disclosure_table_found(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- HTML with a table but missing the required Tarih/Kod/Konu headers
    html_without_table = "<html><body><p>No table here</p></body></html>"
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_html(html_without_table, limit=50)

    # Assert
    assert notifications == []


@pytest.mark.unit
async def test_parse_html_respects_limit_parameter(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture has 5 notifications; ask for only 2
    html_content = (kap_fixture_dir / FIXTURE_HTML_NAME).read_text(encoding="utf-8")
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_html(html_content, limit=2)

    # Assert
    assert len(notifications) == 2


@pytest.mark.unit
async def test_parse_html_extracts_ticker_in_uppercase(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    html_content = (kap_fixture_dir / FIXTURE_HTML_NAME).read_text(encoding="utf-8")
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_html(html_content, limit=50)

    # Assert
    for notif in notifications:
        if notif.ticker is not None:
            assert notif.ticker == notif.ticker.upper(), (
                f"Ticker '{notif.ticker}' should be uppercase"
            )


@pytest.mark.unit
async def test_parse_html_extracts_pdf_urls_as_absolute_urls(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- AKBNK row in fixture has a relative PDF href
    html_content = (kap_fixture_dir / FIXTURE_HTML_NAME).read_text(encoding="utf-8")
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_html(html_content, limit=50)

    # Assert -- every PDF URL must start with http
    for notif in notifications:
        for url in notif.pdf_urls:
            assert url.startswith("http"), f"Expected absolute URL, got: {url}"


# ---------------------------------------------------------------------------
# parse_notification_list -- JSON path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_json_returns_notifications_when_payload_valid(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()  # returns the JSON fixture dict

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert
    assert len(notifications) == 5  # fixture has exactly 5 entries
    assert all(n.kap_id for n in notifications)


@pytest.mark.unit
async def test_parse_json_published_at_is_converted_to_utc(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture timestamps are +03:00 (Istanbul); must be stored as UTC
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert
    for notif in notifications:
        assert notif.published_at.tzinfo == UTC, f"Expected UTC, got {notif.published_at.tzinfo}"


@pytest.mark.unit
async def test_parse_json_skips_rows_with_missing_kap_id(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- inject a malformed item into the payload
    data = {
        "notifications": [
            # Valid row
            {
                "kap_id": "999001",
                "ticker": "AKBNK",
                "subject": "Test",
                "content": "Body",
                "pdf_urls": [],
                "published_at": "2026-05-09T09:00:00+03:00",
            },
            # Invalid row -- missing kap_id key
            {
                "ticker": "THYAO",
                "subject": "Missing ID",
                "pdf_urls": [],
                "published_at": "2026-05-09T10:00:00+03:00",
            },
        ]
    }
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_json_fixture(data, limit=50)

    # Assert -- only the valid row is returned
    assert len(notifications) == 1
    assert notifications[0].kap_id == "999001"


@pytest.mark.unit
async def test_parse_json_skips_rows_with_invalid_date(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    data = {
        "notifications": [
            {
                "kap_id": "888001",
                "ticker": "EREGL",
                "subject": "Test",
                "pdf_urls": [],
                "published_at": "not-a-date",
            }
        ]
    }
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    notifications = scraper._parse_json_fixture(data, limit=50)

    # Assert
    assert notifications == []


# ---------------------------------------------------------------------------
# parse_date
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_date_converts_istanbul_time_to_utc(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- KAP displays times in Turkey/Istanbul (UTC+3)
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    result = scraper._parse_date("09.05.2026 09:45:32")

    # Assert -- 09:45 Istanbul == 06:45 UTC
    assert result is not None
    assert result.hour == 6
    assert result.minute == 45
    assert result.tzinfo == UTC


@pytest.mark.unit
async def test_parse_date_returns_none_when_format_is_unrecognizable(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    result = scraper._parse_date("not-a-date-at-all")

    # Assert
    assert result is None


@pytest.mark.unit
async def test_parse_date_accepts_date_only_format(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- some KAP rows omit the time component
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    result = scraper._parse_date("09.05.2026")

    # Assert
    assert result is not None
    assert result.year == 2026
    assert result.month == 5
    assert result.day == 8  # midnight Istanbul == previous day UTC (UTC+3 -> 21:00 UTC)


# ---------------------------------------------------------------------------
# upsert_batch
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_upsert_batch_returns_zero_counts_when_notification_list_is_empty(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)

    # Act
    result = await scraper.upsert_batch([])

    # Assert
    assert result.fetched == 0
    assert result.inserted == 0
    assert result.updated == 0
    assert result.failed == 0
    mock_repo.upsert.assert_not_called()


@pytest.mark.unit
async def test_upsert_batch_counts_inserts_when_kap_id_is_new(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    mock_repo.get_by_kap_id.return_value = None  # no existing record
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)
    notification = _make_notification(kap_id="900001")

    # Act
    result = await scraper.upsert_batch([notification])

    # Assert
    assert result.fetched == 1
    assert result.inserted == 1
    assert result.updated == 0
    assert result.failed == 0


@pytest.mark.unit
async def test_upsert_batch_counts_updates_when_kap_id_already_exists(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    existing = MagicMock()  # simulate an existing DB row
    mock_repo.get_by_kap_id.return_value = existing
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)
    notification = _make_notification(kap_id="900001")

    # Act
    result = await scraper.upsert_batch([notification])

    # Assert
    assert result.fetched == 1
    assert result.inserted == 0
    assert result.updated == 1
    assert result.failed == 0


@pytest.mark.unit
async def test_upsert_batch_counts_failures_when_repo_upsert_raises(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    mock_repo.get_by_kap_id.return_value = None
    mock_repo.upsert.side_effect = RuntimeError("DB exploded")
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)
    notification = _make_notification(kap_id="900001")

    # Act -- must NOT raise; failure is counted and logged
    result = await scraper.upsert_batch([notification])

    # Assert
    assert result.fetched == 1
    assert result.inserted == 0
    assert result.failed == 1


@pytest.mark.unit
async def test_upsert_batch_continues_after_single_row_failure(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- first row fails, second succeeds
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    mock_repo.get_by_kap_id.return_value = None
    mock_repo.upsert.side_effect = [RuntimeError("first fails"), MagicMock()]
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)
    notifications = [
        _make_notification(kap_id="900001"),
        _make_notification(kap_id="900002"),
    ]

    # Act
    result = await scraper.upsert_batch(notifications)

    # Assert
    assert result.fetched == 2
    assert result.inserted == 1
    assert result.failed == 1


# ---------------------------------------------------------------------------
# run_once
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_run_once_returns_result_with_duration_ms_set(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    mock_repo.get_by_kap_id.return_value = None
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)

    # Act
    result = await scraper.run_once(limit=50)

    # Assert
    assert isinstance(result, ScraperRunResult)
    assert result.duration_ms >= 0
    assert result.fetched > 0  # fixture has 5 rows


@pytest.mark.unit
async def test_run_once_calls_fetch_then_parse_then_upsert(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    mock_repo.get_by_kap_id.return_value = None
    scraper = _make_scraper(kap_fixture_dir, repo=mock_repo)

    with (
        patch.object(scraper, "fetch_latest", wraps=scraper.fetch_latest) as mock_fetch,
        patch.object(
            scraper, "parse_notification_list", wraps=scraper.parse_notification_list
        ) as mock_parse,
        patch.object(scraper, "upsert_batch", wraps=scraper.upsert_batch) as mock_upsert,
    ):
        # Act
        await scraper.run_once()

        # Assert -- each step was called exactly once
        mock_fetch.assert_called_once()
        mock_parse.assert_called_once()
        mock_upsert.assert_called_once()
