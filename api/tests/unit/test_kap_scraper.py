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
from curl_cffi.requests.errors import RequestsError

from app.db.repositories.kap import KapNotificationRepository
from app.services.kap_scraper import (
    _BROWSER_HEADERS,
    KAP_BASE_URL,
    KAP_DISCLOSURES_PATH,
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
    # Each element has a 'basic' sub-object
    assert "basic" in raw[0]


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
            "basic": {
                "disclosureIndex": 1493754,
                "stockCodes": "AKBNK",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 09:45:32",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert len(results) == 1
    assert results[0].kap_id == "1493754"


@pytest.mark.unit
async def test_parse_api_response_maps_stock_codes_to_ticker(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "basic": {
                "disclosureIndex": 1,
                "stockCodes": "AKBNK",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 09:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_api_response_maps_summary_to_subject_and_content(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    summary_text = "Finansal Tablolar ve Bagimsiz Denetci Raporu"
    data = [
        {
            "basic": {
                "disclosureIndex": 2,
                "stockCodes": "AKBNK",
                "relatedStocks": "",
                "summary": summary_text,
                "publishDate": "09.05.2026 09:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].subject == summary_text
    assert results[0].content == summary_text


@pytest.mark.unit
async def test_parse_api_response_raw_html_is_none(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "basic": {
                "disclosureIndex": 3,
                "stockCodes": "THYAO",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 10:00",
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
            "basic": {
                "disclosureIndex": 4,
                "stockCodes": "EREGL",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 11:00",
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
    # Arrange -- "AKBNK, GARAN" -> only "AKBNK" taken
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "basic": {
                "disclosureIndex": 5,
                "stockCodes": "AKBNK, GARAN",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 12:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_api_response_falls_back_to_related_stocks_when_stock_codes_empty(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- stockCodes empty, relatedStocks has the ticker
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "basic": {
                "disclosureIndex": 6,
                "stockCodes": "",
                "relatedStocks": "TUPRS",
                "summary": "Test",
                "publishDate": "09.05.2026 13:00",
            }
        }
    ]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert
    assert results[0].ticker == "TUPRS"


@pytest.mark.unit
async def test_parse_api_response_ticker_is_none_when_both_code_fields_empty(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir)
    data = [
        {
            "basic": {
                "disclosureIndex": 7,
                "stockCodes": "",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 13:30",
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
            "basic": {
                "stockCodes": "AKBNK",
                "relatedStocks": "",
                "summary": "Test",
                "publishDate": "09.05.2026 09:00",
            }
        },
        {
            "basic": {
                "disclosureIndex": 9,
                "stockCodes": "THYAO",
                "relatedStocks": "",
                "summary": "Valid",
                "publishDate": "09.05.2026 10:00",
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
            "basic": {
                "disclosureIndex": 10,
                "stockCodes": "AKBNK",
                "relatedStocks": "",
                "summary": "Test",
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
        {"basic": {"companyName": "NO INDEX"}},  # skipped: missing disclosureIndex
        {"basic": {"disclosureIndex": 1, "summary": "A", "publishDate": "09.05.2026"}},
        {"basic": {"disclosureIndex": 2, "summary": "B", "publishDate": "09.05.2026"}},
    ]

    # Act
    results = scraper._parse_api_response(data, limit=2)

    # Assert -- both good rows survive despite the leading bad row
    assert [r.kap_id for r in results] == ["1", "2"]


@pytest.mark.unit
async def test_parse_api_response_skips_row_when_basic_key_absent(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- an item with no "basic" object at all
    scraper = _make_scraper(kap_fixture_dir)
    data = [{"notBasic": {}}, {"basic": {"disclosureIndex": 5, "publishDate": "09.05.2026"}}]

    # Act
    results = scraper._parse_api_response(data, limit=10)

    # Assert -- the no-basic item is skipped, the valid one survives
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
    # Arrange -- fixture[0] is disclosureIndex=1493754, stockCodes="AKBNK"
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert
    first = notifications[0]
    assert first.kap_id == "1493754"
    assert first.ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_notification_list_multi_code_entry_takes_first_ticker(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture[2] has stockCodes="AKBNK, GARAN"
    scraper = _make_scraper(kap_fixture_dir)
    raw = await scraper.fetch_latest()

    # Act
    notifications = await scraper.parse_notification_list(raw, limit=50)

    # Assert -- only "AKBNK" taken
    third = notifications[2]
    assert third.ticker == "AKBNK"


@pytest.mark.unit
async def test_parse_notification_list_empty_stock_codes_uses_related_stocks(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture[3] has stockCodes="" but relatedStocks="TUPRS"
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


# ---------------------------------------------------------------------------
# curl_cffi wiring -- production live path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_uses_curl_cffi_with_chrome_impersonation_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production path (fixture_dir=None) must use AsyncSession with impersonate='chrome'.

    Wires a fake AsyncSession context manager whose .get() returns a minimal
    real-API-shape list. Asserts the correct URL, impersonate flag, and headers
    are forwarded, and that fetch_latest() returns the parsed JSON list.
    """
    # Arrange -- build a fake response
    sample_data = [
        {
            "basic": {
                "disclosureIndex": 1234567,
                "stockCodes": "THYAO",
                "relatedStocks": "",
                "summary": "Test bildirim",
                "publishDate": "09.05.2026 09:45:32",
            }
        }
    ]

    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json = MagicMock(return_value=sample_data)

    fake_session = AsyncMock()
    fake_session.get = AsyncMock(return_value=fake_response)

    # AsyncSession is used as an async context manager: `async with AsyncSession() as s`
    fake_session_cm = AsyncMock()
    fake_session_cm.__aenter__ = AsyncMock(return_value=fake_session)
    fake_session_cm.__aexit__ = AsyncMock(return_value=False)

    fake_async_session_cls = MagicMock(return_value=fake_session_cm)

    monkeypatch.setattr("app.services.kap_scraper.AsyncSession", fake_async_session_cls)

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    # Production mode: fixture_dir=None
    scraper = KapScraper(mock_client, mock_repo, fixture_dir=None)

    # Act
    result = await scraper.fetch_latest()

    # Assert -- curl_cffi session was opened and get() called with correct args
    fake_async_session_cls.assert_called_once()
    fake_session.get.assert_called_once_with(
        f"{KAP_BASE_URL}{KAP_DISCLOSURES_PATH}",
        headers=_BROWSER_HEADERS,
        impersonate="chrome",
        timeout=10.0,
    )
    assert result == sample_data


@pytest.mark.unit
async def test_fetch_with_retry_retries_then_raises_upstream_error_when_curl_cffi_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When curl_cffi raises RequestsError every attempt, all RETRY_COUNT attempts
    are made and UpstreamError is raised after the last one.

    asyncio.sleep is patched to avoid real delay in the backoff loop.
    """
    from app.exceptions import UpstreamError

    # Arrange -- session.get always raises RequestsError
    fake_session = AsyncMock()
    fake_session.get = AsyncMock(side_effect=RequestsError("simulated WAF timeout"))

    fake_session_cm = AsyncMock()
    fake_session_cm.__aenter__ = AsyncMock(return_value=fake_session)
    fake_session_cm.__aexit__ = AsyncMock(return_value=False)

    fake_async_session_cls = MagicMock(return_value=fake_session_cm)

    monkeypatch.setattr("app.services.kap_scraper.AsyncSession", fake_async_session_cls)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    scraper = KapScraper(mock_client, mock_repo, fixture_dir=None)

    # Act / Assert
    with pytest.raises(UpstreamError, match="KAP fetch failed after"):
        await scraper._fetch_with_retry(f"{KAP_BASE_URL}{KAP_DISCLOSURES_PATH}")

    # All RETRY_COUNT attempts were made
    assert fake_async_session_cls.call_count == RETRY_COUNT
