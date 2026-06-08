"""Pydantic schemas and gate logic for AI extraction of typed filing facts.

Each extraction_type has its own fields model.  EXTRACTION_FIELDS_MODELS maps
the type label to its model class so the service can validate the AI output
generically without branching on the type name.

EXTRACTION_SCHEMA_VERSION tracks the prompt/schema generation so DB rows can
be re-extracted if the field set changes.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# -----------------------------------------------------------------------
# Per-type field models
# All fields are Optional/None by default: the AI may not find every field
# in every filing.  Amounts are float, currencies str, dates ISO strings.
# -----------------------------------------------------------------------


class DividendFields(BaseModel):
    """Typed fields extracted from a dividend announcement."""

    model_config = ConfigDict(extra="forbid")

    amount_per_share: float | None = None
    currency: str | None = None
    dividend_kind: Literal["cash", "stock"] | None = None
    ex_date: str | None = None
    payment_date: str | None = None
    gross_or_net: Literal["gross", "net"] | None = None


class BuybackFields(BaseModel):
    """Typed fields extracted from a share buyback announcement."""

    model_config = ConfigDict(extra="forbid")

    program_amount: float | None = None
    currency: str | None = None
    max_shares: float | None = None
    price_ceiling: float | None = None
    duration_note: str | None = None


class CapitalIncreaseFields(BaseModel):
    """Typed fields extracted from a capital increase announcement."""

    model_config = ConfigDict(extra="forbid")

    amount: float | None = None
    currency: str | None = None
    # Rights ratio as a string, e.g. "1:2" (one new share per two existing).
    rights_ratio: str | None = None
    new_shares: float | None = None
    kind: Literal["rights", "bonus", "paid"] | None = None


class MandAFields(BaseModel):
    """Typed fields extracted from a merger or acquisition announcement."""

    model_config = ConfigDict(extra="forbid")

    deal_value: float | None = None
    currency: str | None = None
    target: str | None = None
    acquirer: str | None = None
    consideration: Literal["cash", "stock", "mixed"] | None = None
    premium_pct: float | None = None


class FinancialResultFields(BaseModel):
    """Typed fields extracted from a financial results disclosure."""

    model_config = ConfigDict(extra="forbid")

    period: str | None = None
    revenue: float | None = None
    net_income: float | None = None
    eps: float | None = None
    currency: str | None = None
    guidance_note: str | None = None
    guidance_direction: Literal["up", "down", "inline", "none"] | None = None


# -----------------------------------------------------------------------
# Registries
# -----------------------------------------------------------------------

# Canonical ordered list of extraction types.  Used to validate that extract()
# is called with a known type and to locate the right prompt file.
EXTRACTION_TYPES: tuple[str, ...] = (
    "dividend",
    "buyback",
    "capital_increase",
    "m_and_a",
    "financial_result",
)

# Single source of truth for type-to-fields-model routing.
EXTRACTION_FIELDS_MODELS: dict[str, type[BaseModel]] = {
    "dividend": DividendFields,
    "buyback": BuybackFields,
    "capital_increase": CapitalIncreaseFields,
    "m_and_a": MandAFields,
    "financial_result": FinancialResultFields,
}

# Increment when the prompt format or any field model changes incompatibly.
EXTRACTION_SCHEMA_VERSION: str = "v1"


# -----------------------------------------------------------------------
# Gate function
# -----------------------------------------------------------------------


def select_extraction_type(category: str | None, event_subtype: str | None) -> str | None:
    """Return the extraction_type label for a given enrichment output, or None.

    Precedence (event_subtype is more specific, checked first):
      1. event_subtype == "share_buyback"                      -> "buyback"
      2. event_subtype == "capital_increase"                   -> "capital_increase"
      3. event_subtype in {"merger_announcement","tender_offer"}-> "m_and_a"
      4. category == "merger_acquisition"                      -> "m_and_a"
      5. category == "dividend"                                -> "dividend"
      6. category == "financial_report"                        -> "financial_result"
      7. else                                                  -> None
    """
    if event_subtype == "share_buyback":
        return "buyback"
    if event_subtype == "capital_increase":
        return "capital_increase"
    if event_subtype in {"merger_announcement", "tender_offer"}:
        return "m_and_a"
    if category == "merger_acquisition":
        return "m_and_a"
    if category == "dividend":
        return "dividend"
    if category == "financial_report":
        return "financial_result"
    return None


# -----------------------------------------------------------------------
# Raw AI output shape
# -----------------------------------------------------------------------


class ExtractionParseOutput(BaseModel):
    """Raw shape the AI extraction prompt returns before field validation.

    The service parses the AI JSON into this model first, then validates
    ``fields`` against the type-specific model from EXTRACTION_FIELDS_MODELS.
    ``evidence`` maps field names to short verbatim quotes from the filing.
    """

    model_config = ConfigDict(extra="forbid")

    fields: dict[str, object]
    evidence: dict[str, str] = Field(default_factory=dict)
    confidence: float = Field(ge=0.0, le=1.0)


# -----------------------------------------------------------------------
# Read endpoint response schema
# -----------------------------------------------------------------------

# Fixed disclaimer text; always present in ExtractionResponseSchema so the
# AI-generated nature of the facts is never implicit.
EXTRACTION_DISCLAIMER: str = (
    "Facts extracted by an AI model from the filing text; verify against the source. "
    "Not investment advice."
)


class ExtractionResponseSchema(BaseModel):
    """Response payload for GET /v1/filings/{filing_id}/extraction.

    status is one of:
      computed        -- fields and evidence are populated with extracted facts.
      pending         -- extraction worker has not run for this filing yet.
      not_applicable  -- this filing type does not produce structured facts.
      unavailable     -- extraction was attempted but failed; see reason.

    fields and evidence are null for all non-computed statuses.
    disclaimer is always present.
    """

    model_config = ConfigDict(frozen=True)

    filing_id: int
    status: str
    extraction_type: str | None = None
    fields: dict[str, object] | None = None
    evidence: dict[str, str] | None = None
    confidence: float | None = None
    schema_version: str | None = None
    reason: str | None = None
    disclaimer: str = EXTRACTION_DISCLAIMER
