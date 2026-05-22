"""Pydantic response schemas for AI enrichment result endpoints."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Category v2 (migration 005): 9 values.
# agm_egm, share_buyback, capital_increase, management_change, related_party
# are collapsed into corporate_action; fine-grain detail moves to event_subtype.
# macro_data is new: captures country-level economic data events (TCMB, TuIK).
# merger_acquisition is new: was missing from v1 (mapped to 'other' if downgraded).
KapCategory = Literal[
    "announcement",
    "dividend",
    "corporate_action",
    "financial_report",
    "material_event",
    "regulatory",
    "merger_acquisition",
    "macro_data",
    "other",
]

KAP_CATEGORY_VALUES: tuple[str, ...] = (
    "announcement",
    "dividend",
    "corporate_action",
    "financial_report",
    "material_event",
    "regulatory",
    "merger_acquisition",
    "macro_data",
    "other",
)

# Fine-grain event classification introduced in PR-5.
# Each value is source-scoped in the prompts but the DB column and Pydantic
# model hold a single flat Literal so cross-source queries work without joins.
# AI responses with values outside this set cause a Pydantic ValidationError,
# which is caught by _parse_enrichment_output and re-raised as AIParseError so
# the worker can retry rather than silently persist bad data.
EventSubtype = Literal[
    "agm_egm",
    "share_buyback",
    "capital_increase",
    "management_change",
    "related_party_transaction",
    "executive_departure",
    "bankruptcy",
    "litigation",
    "regulation_fd",
    "spk_penalty",
    "merger_announcement",
    "tender_offer",
    "inflation_release",
    "policy_rate_decision",
    "fx_reserves",
    "usd_try_rate",
    "employment_report",
    "production_index",
]

EVENT_SUBTYPE_VALUES: tuple[str, ...] = (
    "agm_egm",
    "share_buyback",
    "capital_increase",
    "management_change",
    "related_party_transaction",
    "executive_departure",
    "bankruptcy",
    "litigation",
    "regulation_fd",
    "spk_penalty",
    "merger_announcement",
    "tender_offer",
    "inflation_release",
    "policy_rate_decision",
    "fx_reserves",
    "usd_try_rate",
    "employment_report",
    "production_index",
)


class EnrichmentPendingResponseSchema(BaseModel):
    """Public pending view for an unprocessed KAP notification."""

    model_config = ConfigDict(frozen=True)

    notification_id: int
    status: Literal["pending", "processing"]
    message: str
    retry_after_seconds: int = 30


class AIEnrichmentOutput(BaseModel):
    """Validated structured output returned by the single-call AI prompt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    summary_tr: str = Field(..., min_length=10, max_length=2000)
    summary_en: str = Field(..., min_length=10, max_length=2000)
    sentiment_score: float = Field(..., ge=-1.0, le=1.0)
    category: KapCategory
    event_subtype: EventSubtype | None = None
    importance: Literal["low", "medium", "high"]
    confidence: float = Field(..., ge=0.0, le=1.0)


class SummaryResponseSchema(BaseModel):
    """Public summary view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    summary_tr: str | None
    summary_en: str | None
    processed_at: AwareDatetime


class SentimentResponseSchema(BaseModel):
    """Public sentiment view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    sentiment_score: float | None = Field(
        None,
        description=(
            "Textual tone score in the disclosure, from -1.0 to 1.0. "
            "It is not a stock-price forecast or investment advice."
        ),
    )
    processed_at: AwareDatetime


class ClassifyResponseSchema(BaseModel):
    """Public classification view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    category: str | None
    importance: str | None = Field(
        None,
        description=(
            "Workflow priority estimate for triage. It does not measure expected price impact."
        ),
    )
    processed_at: AwareDatetime
