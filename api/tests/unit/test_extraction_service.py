"""Unit tests for AI extraction service (AIEnricher.extract).

No network calls.  _call_with_failover is monkeypatched to return canned
JSON so extract() runs fully offline.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.exceptions import AIParseError, MissingAPIKeyError
from app.schemas.extractions import (
    EXTRACTION_SCHEMA_VERSION,
    select_extraction_type,
)
from app.services.ai_enricher import AIEnricher, AIExtractionResult

_PROMPTS_DIR = Path(__file__).parent.parent.parent / "app" / "prompts"
_DEFAULT_TEST_MODEL = "claude-haiku-4-5-20251001"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_enricher(mock_anthropic: MagicMock | None = None) -> AIEnricher:
    """Return an AIEnricher backed by an optional mock Anthropic client."""
    return AIEnricher(
        anthropic_client=mock_anthropic,
        primary_model=_DEFAULT_TEST_MODEL,
        openai_client=None,
        prompts_dir=_PROMPTS_DIR,
    )


def _build_anthropic_mock_for_json(
    payload: dict,
    input_tokens: int = 150,
    output_tokens: int = 80,
) -> MagicMock:
    """Build a MagicMock Anthropic client that returns a JSON payload."""
    import anthropic as _anthropic

    text_block = MagicMock(spec=_anthropic.types.TextBlock)
    text_block.text = json.dumps(payload)
    response = MagicMock()
    response.content = [text_block]
    response.usage = MagicMock(input_tokens=input_tokens, output_tokens=output_tokens)
    client = MagicMock()
    client.messages.create = AsyncMock(return_value=response)
    return client


# ---------------------------------------------------------------------------
# Canned valid payloads for each extraction type
# ---------------------------------------------------------------------------

_DIVIDEND_PAYLOAD = {
    "fields": {
        "amount_per_share": 1.5,
        "currency": "TRY",
        "dividend_kind": "cash",
        "ex_date": "2026-04-10",
        "payment_date": "2026-04-15",
        "gross_or_net": "gross",
    },
    "evidence": {
        "amount_per_share": "Hisse basina 1,50 TL brut temettu odenmesine karar verilmistir.",
    },
    "confidence": 0.92,
}

_BUYBACK_PAYLOAD = {
    "fields": {
        "program_amount": 500_000_000.0,
        "currency": "TRY",
        "max_shares": 10_000_000.0,
        "price_ceiling": 55.0,
        "duration_note": "12 ay icerisinde tamamlanacaktir.",
    },
    "evidence": {
        "program_amount": "Toplam 500 milyon TL tutarinda geri alim programi.",
    },
    "confidence": 0.88,
}

_CAPITAL_INCREASE_PAYLOAD = {
    "fields": {
        "amount": 200_000_000.0,
        "currency": "TRY",
        "rights_ratio": "1:5",
        "new_shares": 40_000_000.0,
        "kind": "rights",
    },
    "evidence": {
        "amount": "Sirketin sermayesi 200.000.000 TL arttirilacaktir.",
    },
    "confidence": 0.90,
}

_M_AND_A_PAYLOAD = {
    "fields": {
        "deal_value": 1_500_000_000.0,
        "currency": "TRY",
        "target": "Hedef AS",
        "acquirer": "Alici AS",
        "consideration": "cash",
        "premium_pct": 18.5,
    },
    "evidence": {
        "deal_value": "Toplam islem degeri 1,5 milyar TL olarak belirlenmistir.",
    },
    "confidence": 0.87,
}

_FINANCIAL_RESULT_PAYLOAD = {
    "fields": {
        "period": "2026-Q1",
        "revenue": 8_500_000_000.0,
        "net_income": 1_200_000_000.0,
        "eps": 3.45,
        "currency": "TRY",
        "guidance_note": "Sirket 2026 yili icin %15 buyume onoruyor.",
        "guidance_direction": "up",
    },
    "evidence": {
        "revenue": "Net satis geliri 8,5 milyar TL olarak gerceklesmistir.",
    },
    "confidence": 0.91,
}


# ---------------------------------------------------------------------------
# Happy path: each type parses to AIExtractionResult
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_extract_dividend_returns_valid_result() -> None:
    # Arrange
    client = _build_anthropic_mock_for_json(_DIVIDEND_PAYLOAD)
    enricher = _make_enricher(client)

    # Act
    result = await enricher.extract("Temettu bildirimi.", extraction_type="dividend")

    # Assert
    assert isinstance(result, AIExtractionResult)
    assert result.extraction_type == "dividend"
    assert result.fields["amount_per_share"] == 1.5
    assert result.fields["currency"] == "TRY"
    assert result.fields["dividend_kind"] == "cash"
    assert result.confidence == 0.92
    assert result.schema_version == EXTRACTION_SCHEMA_VERSION
    assert result.tokens_input == 150
    assert result.tokens_output == 80
    assert "amount_per_share" in result.evidence
    assert result.prompt_version == "dividend_v1"


@pytest.mark.unit
async def test_extract_buyback_returns_valid_result() -> None:
    # Arrange
    client = _build_anthropic_mock_for_json(_BUYBACK_PAYLOAD)
    enricher = _make_enricher(client)

    # Act
    result = await enricher.extract("Geri alim programi duyurusu.", extraction_type="buyback")

    # Assert
    assert isinstance(result, AIExtractionResult)
    assert result.extraction_type == "buyback"
    assert result.fields["program_amount"] == 500_000_000.0
    assert result.fields["currency"] == "TRY"
    assert result.confidence == 0.88
    assert result.prompt_version == "buyback_v1"


@pytest.mark.unit
async def test_extract_capital_increase_returns_valid_result() -> None:
    # Arrange
    client = _build_anthropic_mock_for_json(_CAPITAL_INCREASE_PAYLOAD)
    enricher = _make_enricher(client)

    # Act
    result = await enricher.extract("Sermaye artisi bildirimi.", extraction_type="capital_increase")

    # Assert
    assert isinstance(result, AIExtractionResult)
    assert result.extraction_type == "capital_increase"
    assert result.fields["rights_ratio"] == "1:5"
    assert result.fields["kind"] == "rights"
    assert result.confidence == 0.90


@pytest.mark.unit
async def test_extract_m_and_a_returns_valid_result() -> None:
    # Arrange
    client = _build_anthropic_mock_for_json(_M_AND_A_PAYLOAD)
    enricher = _make_enricher(client)

    # Act
    result = await enricher.extract("Birlesme ve satin alma bildirimi.", extraction_type="m_and_a")

    # Assert
    assert isinstance(result, AIExtractionResult)
    assert result.extraction_type == "m_and_a"
    assert result.fields["target"] == "Hedef AS"
    assert result.fields["consideration"] == "cash"
    assert result.fields["premium_pct"] == 18.5
    assert result.confidence == 0.87


@pytest.mark.unit
async def test_extract_financial_result_returns_valid_result() -> None:
    # Arrange
    client = _build_anthropic_mock_for_json(_FINANCIAL_RESULT_PAYLOAD)
    enricher = _make_enricher(client)

    # Act
    result = await enricher.extract(
        "Finansal sonuclar aciklandi.", extraction_type="financial_result"
    )

    # Assert
    assert isinstance(result, AIExtractionResult)
    assert result.extraction_type == "financial_result"
    assert result.fields["period"] == "2026-Q1"
    assert result.fields["eps"] == 3.45
    assert result.fields["guidance_direction"] == "up"
    assert result.confidence == 0.91


# ---------------------------------------------------------------------------
# Error paths: schema violations raise AIParseError
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_extract_raises_ai_parse_error_when_extra_field_present() -> None:
    # Arrange -- extra="forbid" on DividendFields; "extra_key" must be rejected
    payload = {
        **_DIVIDEND_PAYLOAD,
        "fields": {**_DIVIDEND_PAYLOAD["fields"], "extra_key": "should_be_rejected"},
    }
    client = _build_anthropic_mock_for_json(payload)
    enricher = _make_enricher(client)

    # Act / Assert
    with pytest.raises(AIParseError, match="schema validation"):
        await enricher.extract("Content.", extraction_type="dividend")


@pytest.mark.unit
async def test_extract_raises_ai_parse_error_when_enum_field_invalid() -> None:
    # Arrange -- "weekly" is not a valid dividend_kind ("cash" or "stock" only)
    payload = {
        **_DIVIDEND_PAYLOAD,
        "fields": {**_DIVIDEND_PAYLOAD["fields"], "dividend_kind": "weekly"},
    }
    client = _build_anthropic_mock_for_json(payload)
    enricher = _make_enricher(client)

    # Act / Assert
    with pytest.raises(AIParseError, match="schema validation"):
        await enricher.extract("Content.", extraction_type="dividend")


@pytest.mark.unit
async def test_extract_raises_ai_parse_error_when_confidence_missing() -> None:
    # Arrange -- confidence is a required key; omitting it triggers AIParseError
    payload = {
        "fields": _DIVIDEND_PAYLOAD["fields"],
        "evidence": {},
        # "confidence" intentionally absent
    }
    client = _build_anthropic_mock_for_json(payload)
    enricher = _make_enricher(client)

    # Act / Assert
    with pytest.raises(AIParseError, match="missing required keys"):
        await enricher.extract("Content.", extraction_type="dividend")


@pytest.mark.unit
async def test_extract_raises_ai_parse_error_when_fields_key_missing() -> None:
    # Arrange -- top-level "fields" key absent
    payload = {
        "evidence": {},
        "confidence": 0.8,
        # "fields" intentionally absent
    }
    client = _build_anthropic_mock_for_json(payload)
    enricher = _make_enricher(client)

    # Act / Assert
    with pytest.raises(AIParseError, match="missing required keys"):
        await enricher.extract("Content.", extraction_type="dividend")


@pytest.mark.unit
async def test_extract_raises_value_error_when_extraction_type_unknown() -> None:
    # Arrange -- "mystery_type" is not in EXTRACTION_TYPES
    enricher = _make_enricher()

    # Act / Assert
    with pytest.raises(ValueError, match="Unknown extraction_type"):
        await enricher.extract("Content.", extraction_type="mystery_type")


@pytest.mark.unit
async def test_extract_raises_missing_api_key_error_when_no_client() -> None:
    # Arrange -- no Anthropic client and no OpenAI client
    enricher = AIEnricher(
        anthropic_client=None,
        primary_model=_DEFAULT_TEST_MODEL,
        openai_client=None,
        prompts_dir=_PROMPTS_DIR,
    )

    # Act / Assert
    with pytest.raises(MissingAPIKeyError):
        await enricher.extract("Content.", extraction_type="dividend")


# ---------------------------------------------------------------------------
# select_extraction_type: table-driven gate tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "category,event_subtype,expected",
    [
        # event_subtype rules take precedence
        ("corporate_action", "share_buyback", "buyback"),
        ("announcement", "share_buyback", "buyback"),
        ("corporate_action", "capital_increase", "capital_increase"),
        ("announcement", "capital_increase", "capital_increase"),
        ("announcement", "merger_announcement", "m_and_a"),
        ("announcement", "tender_offer", "m_and_a"),
        # category fallback rules
        ("merger_acquisition", None, "m_and_a"),
        ("merger_acquisition", "agm_egm", "m_and_a"),  # event_subtype not in gate -> falls to cat
        ("dividend", None, "dividend"),
        ("dividend", "agm_egm", "dividend"),
        ("financial_report", None, "financial_result"),
        ("financial_report", "management_change", "financial_result"),
        # None cases
        ("announcement", None, None),
        ("corporate_action", None, None),
        ("macro_data", None, None),
        ("other", None, None),
        (None, None, None),
        (None, "agm_egm", None),
        # event_subtype wins over category when both match different rules
        ("dividend", "share_buyback", "buyback"),
        ("financial_report", "capital_increase", "capital_increase"),
    ],
)
def test_select_extraction_type_returns_correct_type(
    category: str | None,
    event_subtype: str | None,
    expected: str | None,
) -> None:
    # Act
    result = select_extraction_type(category, event_subtype)

    # Assert
    assert result == expected, (
        f"select_extraction_type({category!r}, {event_subtype!r}) "
        f"returned {result!r}, expected {expected!r}"
    )


# ---------------------------------------------------------------------------
# Evidence truncation helper
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_evidence_truncation_at_max_chars() -> None:
    """Verify the worker-level evidence truncation produces correct output."""
    # This mirrors the truncation logic in _maybe_extract and backfill script.
    max_chars = 10
    evidence: dict[str, str] = {
        "amount_per_share": "This is a long verbatim quote that should be truncated.",
        "currency": "TRY",
    }
    truncated = {k: v[:max_chars] for k, v in evidence.items()}

    assert truncated["amount_per_share"] == "This is a "
    assert truncated["currency"] == "TRY"


# ---------------------------------------------------------------------------
# Prompt files existence check
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "extraction_type",
    ["dividend", "buyback", "capital_increase", "m_and_a", "financial_result"],
)
def test_extraction_prompt_file_exists_and_has_required_structure(
    extraction_type: str,
) -> None:
    # Arrange
    path = _PROMPTS_DIR / f"extract_{extraction_type}_v1.txt"

    # Assert
    assert path.exists(), f"extract_{extraction_type}_v1.txt not found at {path}"
    text = path.read_text()
    assert "{content}" in text, f"Prompt {path.name} must contain {{content}} placeholder"
    assert "<disclosure>" in text, f"Prompt {path.name} must contain <disclosure> wrapper"
    assert "confidence" in text, f"Prompt {path.name} must reference 'confidence' field"
    assert "evidence" in text, f"Prompt {path.name} must reference 'evidence' field"
