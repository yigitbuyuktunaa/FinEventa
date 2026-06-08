"""Pydantic response schemas for the historical-context endpoint.

All abnormal return values are expressed as decimals (e.g. 0.012 = 1.2 percent).
The disclaimer field is always present and carries a fixed string; it is NOT
an investment prediction.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# The fixed disclaimer text is a constant so it is never mis-spelled across
# callsites, and is exposed in OpenAPI via the Field default.
HISTORICAL_CONTEXT_DISCLAIMER: str = (
    "Historical base rate over the sampled past filings; not a prediction. "
    "Past reactions do not imply future ones."
)

# Low-confidence threshold: fewer than this many samples -> low_confidence=True.
LOW_CONFIDENCE_THRESHOLD: int = 20


class CohortSchema(BaseModel):
    """Describes the peer group used to compute the historical distribution."""

    model_config = ConfigDict(frozen=True)

    basis: Literal["event_subtype", "category"]
    value: str
    source: str
    ticker: str | None


class ReactionStatsSchema(BaseModel):
    """Descriptive statistics for abnormal returns in a cohort.

    All values are decimals: 0.012 means +1.2 percent abnormal return.
    stddev is null when the cohort has fewer than two observations.
    """

    model_config = ConfigDict(frozen=True)

    mean: float | None = Field(
        None, description="Arithmetic mean of abnormal_return_0_1 (decimal, e.g. 0.012 = 1.2%)"
    )
    stddev: float | None = Field(
        None,
        description=(
            "Sample standard deviation of abnormal_return_0_1 (decimal). "
            "Null when fewer than 2 observations."
        ),
    )
    median: float | None = Field(
        None, description="50th-percentile (median) of abnormal_return_0_1 (decimal)"
    )
    p10: float | None = Field(None, description="10th percentile of abnormal_return_0_1 (decimal)")
    p25: float | None = Field(None, description="25th percentile of abnormal_return_0_1 (decimal)")
    p75: float | None = Field(None, description="75th percentile of abnormal_return_0_1 (decimal)")
    p90: float | None = Field(None, description="90th percentile of abnormal_return_0_1 (decimal)")
    share_positive: float | None = Field(
        None, description="Fraction of observations with abnormal_return_0_1 > 0 (0.0 to 1.0)"
    )
    share_negative: float | None = Field(
        None, description="Fraction of observations with abnormal_return_0_1 < 0 (0.0 to 1.0)"
    )


class HistoricalContextResponseSchema(BaseModel):
    """Response payload for GET /v1/filings/{filing_id}/historical-context.

    Returns the historical reaction distribution of similar past filings.
    This is a base rate, NOT a prediction or investment advice.

    window is always "0_1": event date (day 0) through next trading day (day 1).

    When sample_size is 0 or enrichment data is unavailable, stats and
    ticker_cut are null and reason explains why.

    low_confidence is True when sample_size < LOW_CONFIDENCE_THRESHOLD (20).
    Treat the distribution as directional only, not statistically reliable.

    disclaimer is always present and carries the fixed base-rate warning text.
    """

    model_config = ConfigDict(frozen=True)

    filing_id: int
    # window is fixed; always "0_1" (event date + next trading day).
    window: str = "0_1"
    cohort: CohortSchema | None = None
    sample_size: int
    stats: ReactionStatsSchema | None = None
    ticker_cut: ReactionStatsSchema | None = None
    low_confidence: bool
    reason: str | None = None
    disclaimer: str = HISTORICAL_CONTEXT_DISCLAIMER
