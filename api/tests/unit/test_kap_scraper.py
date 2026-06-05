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
from app.exceptions import UpstreamError
from app.services.kap_scraper import (
    KAP_BASE_URL,
    KAP_DISCLOSURE_LIST_PATH,
    KAP_MEMBER_TYPES,
    RETRY_COUNT,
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
async def test_fetch_latest_returns_list_when_json_fixture_exists(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    raw = await scraper.fetch_latest()

    # Assert -- real API shape: a JSON array
    assert isinstance(raw, list)
    assert len(raw) > 0
    # Each element has a 'disclosureBasic' sub-object
    assert "disclosureBasic" in raw[0]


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
# fetch_latest -- production httpx POST path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_posts_to_disclosure_list_endpoint_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production path (fixture_dir=None) must POST to KAP_DISCLOSURE_LIST_PATH
    with a body containing fromDate, toDate, and memberTypes, using the injected
    httpx client.
    """
    # Arrange
    sample_data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 1614109,
                "stockCode": "THYAO",
                "relatedStocks": None,
                "title": "Test bildirim",
                "summary": "Test bildirim ozeti",
                "publishDate": "05.06.2026 09:45:32",
            }
        }
    ]

    fake_response = MagicMock(spec=httpx.Response)
    fake_response.raise_for_status = MagicMock()
    fake_response.json = MagicMock(return_value=sample_data)

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post = AsyncMock(return_value=fake_response)

    mock_repo = AsyncMock(spec=KapNotificationRepository)
    scraper = KapScraper(mock_client, mock_repo, fixture_dir=None)

    # Act
    result = await scraper.fetch_latest()

    # Assert -- httpx client.post called with the correct URL and body shape
    mock_client.post.assert_called_once()
    call_kwargs = mock_client.post.call_args

    posted_url = call_kwargs.args[0] if call_kwargs.args else call_kwargs.kwargs.get("url")
    assert posted_url == f"{KAP_BASE_URL}{KAP_DISCLOSURE_LIST_PATH}"

    posted_json: dict = call_kwargs.kwargs.get("json") or call_kwargs.args[1]
    assert "fromDate" in posted_json
    assert "toDate" in posted_json
    assert posted_json["memberTypes"] == KAP_MEMBER_TYPES

    # fromDate and toDate must be the same (today) and in DD.MM.YYYY format
    assert posted_json["fromDate"] == posted_json["toDate"]
    date_str: str = posted_json["fromDate"]
    parts = date_str.split(".")
    assert len(parts) == 3 and len(parts[2]) == 4

    assert result == sample_data


@pytest.mark.unit
async def test_fetch_with_retry_retries_then_raises_upstream_error_when_httpx_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When httpx raises TimeoutException on every attempt, all RETRY_COUNT
    attempts are made and UpstreamError is raised after the last one.

    asyncio.sleep is patched to avoid real delay in the backoff loop.
    """
    # Arrange -- client.post always raises TimeoutException
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("simulated timeout"))

    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    mock_repo = AsyncMock(spec=KapNotificationRepository)
    scraper = KapScraper(mock_client, mock_repo, fixture_dir=None)

    body = {"fromDate": "05.06.2026", "toDate": "05.06.2026", "memberTypes": KAP_MEMBER_TYPES}

    # Act / Assert
    with pytest.raises(UpstreamError, match="KAP fetch failed after"):
        await scraper._fetch_with_retry(f"{KAP_BASE_URL}{KAP_DISCLOSURE_LIST_PATH}", body)

    # All RETRY_COUNT attempts were made
    assert mock_client.post.call_count == RETRY_COUNT


# ---------------------------------------------------------------------------
# _parse_api_response -- field mapping
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_api_response_maps_disclosure_index_to_kap_id(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 1493754,
                "stockCode": "AKBNK",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 09:45:32",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert len(results) == 1
    assert results[0].kap_id == "1493754"


@pytest.mark.unit
async def test_parse_api_response_maps_stock_code_to_ticker(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 1,
                "stockCode": "AKBNK",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 09:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_api_response_maps_title_to_subject_and_summary_to_content(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    title_text = "Finansal Tablolar ve Bagimsiz Denetci Raporu"
    summary_text = "Finansal Tablolar Ozeti"
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 2,
                "stockCode": "AKBNK",
                "relatedStocks": None,
                "title": title_text,
                "summary": summary_text,
                "publishDate": "05.06.2026 09:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert -- title -> subject, summary -> content
    assert results[0].subject == title_text
    assert results[0].content == summary_text


@pytest.mark.unit
async def test_parse_api_response_raw_html_is_none(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 3,
                "stockCode": "THYAO",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 10:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert -- the list endpoint has no HTML
    assert results[0].raw_html is None


@pytest.mark.unit
async def test_parse_api_response_pdf_urls_is_empty_list(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 4,
                "stockCode": "EREGL",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 11:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert -- the list endpoint provides no attachment URLs
    assert results[0].pdf_urls == []


# ---------------------------------------------------------------------------
# _parse_api_response -- multi-code and fallback ticker
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_api_response_takes_first_ticker_when_multiple_codes(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- "AKBNK,GARAN" -> only "AKBNK" taken
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 5,
                "stockCode": "AKBNK,GARAN",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 12:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_api_response_falls_back_to_related_stocks_when_stock_code_is_null(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- stockCode is null, relatedStocks has the ticker
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 6,
                "stockCode": None,
                "relatedStocks": "TUPRS",
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 13:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker == "TUPRS"


@pytest.mark.unit
async def test_parse_api_response_ticker_is_none_when_both_code_fields_null(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 7,
                "stockCode": None,
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 13:30",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker is None


# ---------------------------------------------------------------------------
# _parse_api_response -- row skipping
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_api_response_skips_row_with_warning_when_disclosure_index_missing(
    kap_fixture_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- item has no disclosureIndex
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "stockCode": "AKBNK",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "05.06.2026 09:00",
            }
        },
        {
            "disclosureBasic": {
                "disclosureIndex": 9,
                "stockCode": "THYAO",
                "relatedStocks": None,
                "title": "Valid",
                "summary": "Valid ozet",
                "publishDate": "05.06.2026 10:00",
            }
        },
    ]
    warnings_logged: list[str] = []

    def _spy_warning(event: str, **kwargs: object) -> None:
        warnings_logged.append(event)

    monkeypatch.setattr(scraper._logger, "warning", _spy_warning)

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert -- only the valid row is returned; a warning was logged for the bad one
    assert len(results) == 1
    assert results[0].kap_id == "9"
    assert any("kap_api_row_skipped" in w for w in warnings_logged)


@pytest.mark.unit
async def test_parse_api_response_skips_row_with_warning_when_publish_date_unparseable(
    kap_fixture_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "disclosureBasic": {
                "disclosureIndex": 10,
                "stockCode": "AKBNK",
                "relatedStocks": None,
                "title": "Test",
                "summary": "Test ozet",
                "publishDate": "not-a-date",
            }
        },
    ]
    warnings_logged: list[str] = []

    def _spy_warning(event: str, **kwargs: object) -> None:
        warnings_logged.append(event)

    monkeypatch.setattr(scraper._logger, "warning", _spy_warning)

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results == []
    assert any("kap_api_row_skipped" in w for w in warnings_logged)


@pytest.mark.unit
async def test_parse_api_response_skips_row_with_warning_when_disclosure_basic_absent(
    kap_fixture_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- item has no disclosureBasic key at all
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {"notDisclosureBasic": {}},
        {
            "disclosureBasic": {
                "disclosureIndex": 11,
                "stockCode": "AKBNK",
                "relatedStocks": None,
                "title": "Valid",
                "summary": "Valid ozet",
                "publishDate": "05.06.2026 09:00",
            }
        },
    ]
    warnings_logged: list[str] = []

    def _spy_warning(event: str, **kwargs: object) -> None:
        warnings_logged.append(event)

    monkeypatch.setattr(scraper._logger, "warning", _spy_warning)

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert len(results) == 1
    assert results[0].kap_id == "11"
    assert any("kap_api_row_skipped" in w for w in warnings_logged)


# ---------------------------------------------------------------------------
# _parse_api_response -- limit
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_api_response_respects_limit_parameter(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture has 5 notifications; ask for only 3
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    results = scraper._parse_api_response(raw, limit=3)

    # Assert
    assert len(results) == 3


@pytest.mark.unit
async def test_parse_api_response_skipped_rows_do_not_consume_limit(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- a bad row first, then two good rows; limit=2 must return both
    # good rows (slicing data[:limit] up front would have dropped the second).
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {"disclosureBasic": {"companyTitle": "NO INDEX"}},  # skipped: missing disclosureIndex
        {
            "disclosureBasic": {
                "disclosureIndex": 1,
                "stockCode": None,
                "relatedStocks": None,
                "title": "A",
                "summary": "A ozet",
                "publishDate": "05.06.2026",
            }
        },
        {
            "disclosureBasic": {
                "disclosureIndex": 2,
                "stockCode": None,
                "relatedStocks": None,
                "title": "B",
                "summary": "B ozet",
                "publishDate": "05.06.2026",
            }
        },
    ]

    # Act
    results = scraper._parse_api_response(data, limit=2)

    # Assert -- both good rows survive despite the leading bad row
    assert [r.kap_id for r in results] == ["1", "2"]


@pytest.mark.unit
async def test_parse_api_response_skips_row_when_disclosure_basic_key_absent(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- an item with no "disclosureBasic" object at all
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {"notDisclosureBasic": {}},
        {
            "disclosureBasic": {
                "disclosureIndex": 5,
                "stockCode": None,
                "relatedStocks": None,
                "title": "Valid",
                "summary": "Valid ozet",
                "publishDate": "05.06.2026",
            }
        },
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert -- the no-disclosureBasic item is skipped, the valid one survives
    assert [r.kap_id for r in results] == ["5"]


# ---------------------------------------------------------------------------
# _parse_date -- all accepted formats
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_date_converts_absolute_datetime_with_seconds_to_utc(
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
    assert result.second == 32
    assert result.tzinfo == UTC


@pytest.mark.unit
async def test_parse_date_converts_absolute_datetime_without_seconds_to_utc(
    kap_fixture_dir: Path,
) -> None:
    scraper = _make_scraper(kap_fixture_dir)

    result = scraper._parse_date("09.05.2026 09:45")

    assert result is not None
    assert result.hour == 6
    assert result.minute == 45
    assert result.tzinfo == UTC


@pytest.mark.unit
async def test_parse_date_accepts_date_only_format(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- some rows omit the time component
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    result = scraper._parse_date("09.05.2026")

    # Assert -- midnight Istanbul (00:00+03:00) == 21:00 UTC previous day
    assert result is not None
    assert result.year == 2026
    assert result.month == 5
    assert result.day == 8  # midnight Istanbul == previous day UTC
    assert result.tzinfo == UTC


@pytest.mark.unit
async def test_parse_date_handles_bugun_relative_date(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- "Bugün 10:12" means today (Istanbul) at 10:12
    scraper = _make_scraper(kap_fixture_dir)

    # Act
    result = scraper._parse_date("Bugün 10:12")

    # Assert -- result is today in Istanbul at 10:12, converted to UTC
    assert result is not None
    assert result.tzinfo == UTC
    # 10:12 Istanbul == 07:12 UTC
    assert result.hour == 7
    assert result.minute == 12


@pytest.mark.unit
async def test_parse_date_handles_bugun_ascii_variant(
    kap_fixture_dir: Path,
) -> None:
    # "Bugun" (no umlaut) must work identically to "Bugün"
    scraper = _make_scraper(kap_fixture_dir)

    result_unicode = scraper._parse_date("Bugün 10:12")
    result_ascii = scraper._parse_date("Bugun 10:12")

    assert result_unicode is not None
    assert result_ascii is not None
    assert result_unicode.hour == result_ascii.hour
    assert result_unicode.minute == result_ascii.minute


@pytest.mark.unit
async def test_parse_date_handles_dun_relative_date(
    kap_fixture_dir: Path,
) -> None:
    # "Dün 09:00" means yesterday (Istanbul) at 09:00
    scraper = _make_scraper(kap_fixture_dir)

    result_today = scraper._parse_date("Bugün 09:00")
    result_yesterday = scraper._parse_date("Dün 09:00")

    assert result_today is not None
    assert result_yesterday is not None
    # Yesterday must be exactly 1 day before today at the same time
    from datetime import timedelta

    assert result_today - result_yesterday == timedelta(days=1)


@pytest.mark.unit
async def test_parse_date_returns_none_when_format_is_unrecognizable(
    kap_fixture_dir: Path,
) -> None:
    scraper = _make_scraper(kap_fixture_dir)

    result = scraper._parse_date("not-a-date-at-all")

    assert result is None


# ---------------------------------------------------------------------------
# parse_notification_list -- end-to-end fixture flow
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parse_notification_list_end_to_end_against_fixture(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert -- fixture has 5 entries; all must parse successfully
    assert len(notifications) == 5
    assert all(n.kap_id for n in notifications)
    assert all(n.published_at.tzinfo == UTC for n in notifications)


@pytest.mark.unit
async def test_parse_notification_list_first_entry_is_akbnk(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture[0] is disclosureIndex=1614109, stockCode="AKBNK"
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert
    first = notifications[0]
    assert first.kap_id == "1614109"
    assert first.ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_notification_list_multi_code_entry_takes_first_ticker(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture[2] has stockCode="AKBNK,GARAN"
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert -- only "AKBNK" taken
    third = notifications[2]
    assert third.ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_notification_list_null_stock_code_uses_related_stocks(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture[3] has stockCode=null but relatedStocks="TUPRS"
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert
    fourth = notifications[3]
    assert fourth.ticker == "TUPRS"


@pytest.mark.unit
async def test_parse_notification_list_respects_limit(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=2)

    # Assert
    assert len(notifications) == 2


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
