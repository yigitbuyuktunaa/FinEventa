"""AI enrichment service wrapping Anthropic with an Anthropic-internal failover.

All public methods are async.  Callers never touch the SDK clients directly;
every AI call goes through this class so timeout, retry, cost tracking, and
failover logic live in exactly one place.

Dependency injection:
    enricher = AIEnricher(
        anthropic_client=AsyncAnthropic(api_key=...),
        primary_model="claude-haiku-4-5-20251001",
        failover_model="claude-sonnet-4-6",
    )

When ANTHROPIC_API_KEY is absent, pass anthropic_client=None.  Calling any
enrichment method will raise MissingAPIKeyError immediately (no silent
degradation, so the worker can log and skip rather than hang).

Failover is Anthropic-internal: primary model is tried first; on
TimeoutError or anthropic.APIError the same client retries with the failover
model.  Cost is priced against whichever model produced the response.
"""

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anthropic
from anthropic import AsyncAnthropic
from pydantic import ValidationError as PydanticValidationError

from app.exceptions import AIParseError, AIUpstreamError, MissingAPIKeyError
from app.schemas.ai import KAP_CATEGORY_VALUES, AIEnrichmentOutput
from app.schemas.extractions import (
    EXTRACTION_FIELDS_MODELS,
    EXTRACTION_SCHEMA_VERSION,
    EXTRACTION_TYPES,
    ExtractionParseOutput,
)
from app.utils.costs import calculate_cost_usd
from app.utils.logging import get_logger

logger = get_logger(__name__)

# Source-to-prompt routing introduced in PR-5.
# Maps the source field (from kap_notifications.source) to a prompt file stem.
# The final filename is "{prompt_id}.txt" loaded from the prompts directory.
_SOURCE_PROMPT_MAP: dict[str, str] = {
    "kap": "enrich_kap_v1",
    "sec_edgar": "enrich_sec_edgar_v1",
    "tcmb_evds": "enrich_tcmb_v1",
    "tuik": "enrich_tuik_v1",
}

# Fallback for unknown or absent source values.
_DEFAULT_GENERIC_PROMPT_ID: str = "enrich_generic_v1"

# Per-call timeout in seconds (CLAUDE.md 4.2)
AI_TIMEOUT_SECONDS: float = 10.0

# Max completion tokens per call -- kept low to enforce concise output.
MAX_TOKENS_SUMMARY: int = 300
MAX_TOKENS_SENTIMENT: int = 150
MAX_TOKENS_CLASSIFY: int = 100
MAX_TOKENS_ENRICH: int = 700
MAX_TOKENS_EXTRACT: int = 600

# Retry configuration
MAX_RETRIES: int = 3
RETRY_BASE_DELAY_SECONDS: float = 1.0  # doubles each retry (exponential backoff)

_PROMPTS_DEFAULT_DIR: Path = Path(__file__).parent.parent / "prompts"


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AISummaryResult:
    """Structured result from the summarize() call."""

    summary_tr: str
    summary_en: str
    tokens_input: int
    tokens_output: int
    cost_usd: float
    model: str
    prompt_version: str


@dataclass(frozen=True)
class AISentimentResult:
    """Structured result from the sentiment() call."""

    sentiment_score: float
    tokens_input: int
    tokens_output: int
    cost_usd: float
    model: str
    prompt_version: str


@dataclass(frozen=True)
class AIClassifyResult:
    """Structured result from the classify() call."""

    category: str
    importance: str
    tokens_input: int
    tokens_output: int
    cost_usd: float
    model: str
    prompt_version: str


@dataclass(frozen=True)
class AIEnrichmentResult:
    """Structured result from the single-call enrich() path."""

    summary_tr: str
    summary_en: str
    sentiment_score: float
    category: str
    importance: str
    confidence_score: float
    tokens_input: int
    tokens_output: int
    latency_ms: int
    cost_usd: float
    model: str
    prompt_version: str
    # event_subtype captures fine-grain detail for corporate_action rows.
    # Populated by the AI prompt in PR-5; defaults to None until then.
    event_subtype: str | None = None


@dataclass(frozen=True)
class AIExtractionResult:
    """Structured result from the single-call extract() path."""

    extraction_type: str
    fields: dict[str, object]
    evidence: dict[str, str]
    confidence: float
    schema_version: str
    tokens_input: int
    tokens_output: int
    latency_ms: int
    cost_usd: float
    model: str
    prompt_version: str


# ---------------------------------------------------------------------------
# AIEnricher
# ---------------------------------------------------------------------------


class AIEnricher:
    """Thin wrapper around the Anthropic SDK with Anthropic-internal failover.

    Handles timeout, exponential-backoff retry, JSON parsing, and cost tracking
    for every AI call.  Never call the SDK clients directly from outside this class.

    Failover: primary_model is tried first; on TimeoutError or anthropic.APIError
    the call is retried using failover_model (a second Anthropic model).  Cost is
    priced against whichever model produced the response.
    """

    def __init__(
        self,
        anthropic_client: AsyncAnthropic | None,
        primary_model: str,
        failover_model: str = "claude-sonnet-4-6",
        prompts_dir: Path | None = None,
    ) -> None:
        self._anthropic = anthropic_client
        self._primary_model = primary_model
        self._failover_model = failover_model
        self._prompts_dir = prompts_dir if prompts_dir is not None else _PROMPTS_DEFAULT_DIR

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def summarize(
        self,
        content: str,
        prompt_version: str = "v1",
    ) -> AISummaryResult:
        """DEPRECATED in Sprint 2: kept for backward compatibility during
        single-call enrich() stabilization. Slated for removal in Sprint 3
        once production-validated. Use enrich() for new call sites.

        Produce Turkish and English investor summaries for a KAP disclosure.

        Args:
            content:        Raw disclosure text (content or subject field).
            prompt_version: Prompt file version suffix, e.g. "v1".

        Returns:
            AISummaryResult with summary_tr, summary_en, token counts, cost.

        Raises:
            MissingAPIKeyError: When the Anthropic client is absent.
            AIParseError:       When the response JSON is malformed or missing keys.
            AIUpstreamError:    When all retries on primary and failover are exhausted.
        """
        prompt = self._load_prompt(f"summarize_{prompt_version}.txt")
        user_message = prompt.replace("{content}", content)

        raw, model_used = await self._call_with_failover(
            user_message=user_message,
            max_tokens=MAX_TOKENS_SUMMARY,
            call_label="summarize",
        )

        parsed = self._parse_json(raw, required_keys={"summary_tr", "summary_en"})

        tokens_in = raw.get("tokens_input", 0)
        tokens_out = raw.get("tokens_output", 0)
        cost = calculate_cost_usd(tokens_in, tokens_out, model=model_used)

        logger.info(
            "ai_summarize_completed",
            model=model_used,
            prompt_version=prompt_version,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            cost_usd=cost,
        )

        return AISummaryResult(
            summary_tr=parsed["summary_tr"],
            summary_en=parsed["summary_en"],
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            cost_usd=cost,
            model=model_used,
            prompt_version=prompt_version,
        )

    async def enrich(
        self,
        content: str,
        source: str | None = None,
        prompt_version: str | None = None,
    ) -> AIEnrichmentResult:
        """Analyze a disclosure with one structured JSON AI call.

        Routing precedence:
          1. Explicit prompt_version override -> "enrich_{prompt_version}.txt"
             (backward compat for callers that pass prompt_version="v2" etc.)
          2. Known source -> _SOURCE_PROMPT_MAP[source]
          3. Unknown source or None -> _DEFAULT_GENERIC_PROMPT_ID (with warning log)

        The prompt_version field in AIEnrichmentResult reflects the resolved
        prompt stem without the "enrich_" prefix.  Starting with PR-5 this
        will be values like "kap_v1", "sec_edgar_v1", "generic_v1" rather than
        the legacy "v1" or "v2".  Old DB rows that carry "v1" or "v2" are not
        affected -- the column is VARCHAR with no constraint.
        """
        if prompt_version is not None:
            prompt_id = f"enrich_{prompt_version}"
        elif source in _SOURCE_PROMPT_MAP:
            prompt_id = _SOURCE_PROMPT_MAP[source]
        else:
            prompt_id = _DEFAULT_GENERIC_PROMPT_ID
            if source is not None:
                logger.warning(
                    "ai_enrich_unknown_source_fallback",
                    source=source,
                    fallback=prompt_id,
                )

        prompt = self._load_prompt(f"{prompt_id}.txt")
        user_message = prompt.replace("{content}", content)
        started_ms = int(time.monotonic() * 1000)

        raw, model_used = await self._call_with_failover(
            user_message=user_message,
            max_tokens=MAX_TOKENS_ENRICH,
            call_label="enrich",
        )
        latency_ms = int(time.monotonic() * 1000) - started_ms
        parsed = self._parse_enrichment_output(raw)

        tokens_in = raw.get("tokens_input", 0)
        tokens_out = raw.get("tokens_output", 0)
        cost = calculate_cost_usd(tokens_in, tokens_out, model=model_used)

        # Strip the "enrich_" prefix so DB stores "kap_v1", "sec_edgar_v1", etc.
        resolved_prompt_version = prompt_id.replace("enrich_", "", 1)

        logger.info(
            "ai_enrich_completed",
            model=model_used,
            prompt_version=resolved_prompt_version,
            source=source,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            latency_ms=latency_ms,
            cost_usd=cost,
            category=parsed.category,
            event_subtype=parsed.event_subtype,
            importance=parsed.importance,
            confidence_score=parsed.confidence,
        )

        return AIEnrichmentResult(
            summary_tr=parsed.summary_tr,
            summary_en=parsed.summary_en,
            sentiment_score=round(parsed.sentiment_score, 2),
            category=parsed.category,
            event_subtype=parsed.event_subtype,
            importance=parsed.importance,
            confidence_score=round(parsed.confidence, 3),
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            latency_ms=latency_ms,
            cost_usd=cost,
            model=model_used,
            prompt_version=resolved_prompt_version,
        )

    async def extract(
        self,
        content: str,
        *,
        extraction_type: str,
        prompt_version: str | None = None,
    ) -> AIExtractionResult:
        """Extract typed structured facts from a filing with one AI call.

        Args:
            content:         Raw filing text to analyze.
            extraction_type: One of EXTRACTION_TYPES (e.g. "dividend").
            prompt_version:  Optional prompt version override.  When None,
                             defaults to "v1" and uses prompt file
                             extract_{extraction_type}_v1.txt.  Pass an
                             explicit value such as "v2" to load
                             extract_{extraction_type}_v2.txt.

        Returns:
            AIExtractionResult with typed fields, evidence, tokens, and cost.

        Raises:
            ValueError:         When extraction_type is not in EXTRACTION_TYPES.
            MissingAPIKeyError: When no AI provider client is available.
            AIParseError:       When the AI response JSON is malformed or the
                                fields fail per-type schema validation.
            AIUpstreamError:    When all retries are exhausted.
        """
        if extraction_type not in EXTRACTION_TYPES:
            raise ValueError(
                f"Unknown extraction_type '{extraction_type}'. "
                f"Must be one of: {', '.join(EXTRACTION_TYPES)}."
            )

        resolved_version = prompt_version if prompt_version is not None else "v1"
        prompt_file = f"extract_{extraction_type}_{resolved_version}.txt"
        prompt = self._load_prompt(prompt_file)
        user_message = prompt.replace("{content}", content)
        started_ms = int(time.monotonic() * 1000)

        raw, model_used = await self._call_with_failover(
            user_message=user_message,
            max_tokens=MAX_TOKENS_EXTRACT,
            call_label="extract",
        )
        latency_ms = int(time.monotonic() * 1000) - started_ms
        parsed = self._parse_extraction_output(raw, extraction_type)

        tokens_in = raw.get("tokens_input", 0)
        tokens_out = raw.get("tokens_output", 0)
        cost = calculate_cost_usd(tokens_in, tokens_out, model=model_used)

        # Resolved prompt_version label stored in DB (e.g. "dividend_v1").
        stored_prompt_version = f"{extraction_type}_{resolved_version}"

        logger.info(
            "ai_extract_completed",
            model=model_used,
            extraction_type=extraction_type,
            prompt_version=stored_prompt_version,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            latency_ms=latency_ms,
            cost_usd=cost,
            confidence=parsed.confidence,
        )

        return AIExtractionResult(
            extraction_type=extraction_type,
            fields=parsed.fields,
            evidence=parsed.evidence,
            confidence=parsed.confidence,
            schema_version=EXTRACTION_SCHEMA_VERSION,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            latency_ms=latency_ms,
            cost_usd=cost,
            model=model_used,
            prompt_version=stored_prompt_version,
        )

    async def sentiment(
        self,
        content: str,
        prompt_version: str = "v1",
    ) -> AISentimentResult:
        """DEPRECATED in Sprint 2: kept for backward compatibility during
        single-call enrich() stabilization. Slated for removal in Sprint 3
        once production-validated. Use enrich() for new call sites.

        Score investor sentiment for a KAP disclosure.

        Returns:
            AISentimentResult with sentiment_score in [-1.0, 1.0].

        Raises:
            MissingAPIKeyError, AIParseError, AIUpstreamError.
        """
        prompt = self._load_prompt(f"sentiment_{prompt_version}.txt")
        user_message = prompt.replace("{content}", content)

        raw, model_used = await self._call_with_failover(
            user_message=user_message,
            max_tokens=MAX_TOKENS_SENTIMENT,
            call_label="sentiment",
        )

        parsed = self._parse_json(raw, required_keys={"sentiment_score"})
        score = float(parsed["sentiment_score"])
        if not (-1.0 <= score <= 1.0):
            raise AIParseError(f"sentiment_score {score} out of range [-1.0, 1.0]")

        tokens_in = raw.get("tokens_input", 0)
        tokens_out = raw.get("tokens_output", 0)
        cost = calculate_cost_usd(tokens_in, tokens_out, model=model_used)

        logger.info(
            "ai_sentiment_completed",
            model=model_used,
            prompt_version=prompt_version,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            cost_usd=cost,
            sentiment_score=score,
        )

        return AISentimentResult(
            sentiment_score=round(score, 2),
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            cost_usd=cost,
            model=model_used,
            prompt_version=prompt_version,
        )

    async def classify(
        self,
        content: str,
        prompt_version: str = "v2",
    ) -> AIClassifyResult:
        """DEPRECATED in Sprint 2: kept for backward compatibility during
        single-call enrich() stabilization. Slated for removal in Sprint 3
        once production-validated. Use enrich() for new call sites.

        Classify a KAP disclosure into a category and importance level.

        Returns:
            AIClassifyResult with category and importance strings.

        Raises:
            MissingAPIKeyError, AIParseError, AIUpstreamError.
        """
        prompt = self._load_prompt(f"classify_{prompt_version}.txt")
        user_message = prompt.replace("{content}", content)

        raw, model_used = await self._call_with_failover(
            user_message=user_message,
            max_tokens=MAX_TOKENS_CLASSIFY,
            call_label="classify",
        )

        parsed = self._parse_json(raw, required_keys={"category", "importance"})

        if parsed["category"] not in KAP_CATEGORY_VALUES:
            raise AIParseError(
                f"Unexpected category value: '{parsed['category']}'. "
                f"Must be one of: {', '.join(KAP_CATEGORY_VALUES)}."
            )
        if parsed["importance"] not in {"low", "medium", "high"}:
            raise AIParseError(
                f"Unexpected importance value: '{parsed['importance']}'. "
                "Must be 'low', 'medium', or 'high'."
            )

        tokens_in = raw.get("tokens_input", 0)
        tokens_out = raw.get("tokens_output", 0)
        cost = calculate_cost_usd(tokens_in, tokens_out, model=model_used)

        logger.info(
            "ai_classify_completed",
            model=model_used,
            prompt_version=prompt_version,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            cost_usd=cost,
            category=parsed["category"],
            importance=parsed["importance"],
        )

        return AIClassifyResult(
            category=parsed["category"],
            importance=parsed["importance"],
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            cost_usd=cost,
            model=model_used,
            prompt_version=prompt_version,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load_prompt(self, filename: str) -> str:
        """Read a prompt file from the prompts directory.

        Raises:
            FileNotFoundError if the file does not exist (config error, not AI error).
        """
        path = self._prompts_dir / filename
        return path.read_text(encoding="utf-8")

    async def _call_with_failover(
        self,
        user_message: str,
        max_tokens: int,
        call_label: str,
    ) -> tuple[dict[str, Any], str]:
        """Attempt primary Anthropic model; fall back to failover Anthropic model on error.

        Returns:
            Tuple of (raw_result_dict, model_name_used).
            raw_result_dict always contains "text", "tokens_input", "tokens_output".

        Raises:
            MissingAPIKeyError: When the Anthropic client is not configured.
            AIUpstreamError:    When both primary and failover exhausted all retries.
        """
        if self._anthropic is None:
            raise MissingAPIKeyError("Set ANTHROPIC_API_KEY.")

        try:
            result = await self._call_anthropic_with_retry(
                user_message=user_message,
                max_tokens=max_tokens,
                call_label=call_label,
                model=self._primary_model,
            )
            return result, self._primary_model
        except (TimeoutError, anthropic.APIError) as exc:
            logger.warning(
                "ai_primary_failed_falling_over",
                call_label=call_label,
                primary_model=self._primary_model,
                failover_model=self._failover_model,
                error=str(exc),
            )

        try:
            result = await self._call_anthropic_with_retry(
                user_message=user_message,
                max_tokens=max_tokens,
                call_label=call_label,
                model=self._failover_model,
            )
            return result, self._failover_model
        except (TimeoutError, anthropic.APIError) as exc:
            raise AIUpstreamError(
                f"Both primary ({self._primary_model}) and failover ({self._failover_model}) "
                f"exhausted all retries for '{call_label}': {exc}"
            ) from exc

    async def _call_anthropic_with_retry(
        self,
        user_message: str,
        max_tokens: int,
        call_label: str,
        model: str,
    ) -> dict[str, Any]:
        """Call Anthropic Messages API with exponential backoff retry.

        Args:
            model: Anthropic model identifier to use for this call.

        Raises:
            asyncio.TimeoutError: When the call times out after all retries.
            anthropic.APIError:   When Anthropic returns a non-retryable error.
        """
        if self._anthropic is None:
            raise MissingAPIKeyError("Anthropic client is not configured. Set ANTHROPIC_API_KEY.")

        last_exc: Exception = RuntimeError("unreachable")
        for attempt in range(MAX_RETRIES):
            try:
                response = await asyncio.wait_for(
                    self._anthropic.messages.create(
                        model=model,
                        max_tokens=max_tokens,
                        messages=[{"role": "user", "content": user_message}],
                    ),
                    timeout=AI_TIMEOUT_SECONDS,
                )
                # response.content is a union of block types; only TextBlock has .text.
                first = response.content[0] if response.content else None
                text = first.text if isinstance(first, anthropic.types.TextBlock) else ""
                return {
                    "text": text,
                    "tokens_input": response.usage.input_tokens,
                    "tokens_output": response.usage.output_tokens,
                }
            except TimeoutError as exc:
                last_exc = exc
                logger.warning(
                    "ai_anthropic_timeout",
                    call_label=call_label,
                    model=model,
                    attempt=attempt + 1,
                    max_retries=MAX_RETRIES,
                )
            except anthropic.RateLimitError as exc:
                last_exc = exc
                delay = RETRY_BASE_DELAY_SECONDS * (2**attempt)
                logger.warning(
                    "ai_anthropic_rate_limited",
                    call_label=call_label,
                    model=model,
                    attempt=attempt + 1,
                    retry_in_seconds=delay,
                )
            except anthropic.APIStatusError as exc:
                # 5xx errors are retried; 4xx (except 429) are not.
                if exc.status_code >= 500:
                    last_exc = exc
                    delay = RETRY_BASE_DELAY_SECONDS * (2**attempt)
                    logger.warning(
                        "ai_anthropic_server_error",
                        call_label=call_label,
                        model=model,
                        attempt=attempt + 1,
                        status_code=exc.status_code,
                        retry_in_seconds=delay,
                    )
                else:
                    raise

            if attempt < MAX_RETRIES - 1:
                delay = RETRY_BASE_DELAY_SECONDS * (2**attempt)
                await asyncio.sleep(delay)

        raise last_exc

    @staticmethod
    def _parse_json(
        raw: dict[str, Any],
        required_keys: set[str],
    ) -> dict[str, Any]:
        """Parse the 'text' field of a raw result dict into JSON.

        Args:
            raw:           The dict returned by _call_with_failover (has "text" key).
            required_keys: Keys that must be present in the parsed JSON.

        Returns:
            The parsed JSON dict.

        Raises:
            AIParseError: If text is not valid JSON or required keys are missing.
        """
        text = raw.get("text", "")
        stripped = text.strip()
        if stripped.startswith("```"):
            stripped = stripped.removeprefix("```json").removeprefix("```").rstrip("`").strip()
        try:
            parsed: dict[str, Any] = json.loads(stripped)
        except json.JSONDecodeError as exc:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
            raise AIParseError(f"AI response is not valid JSON. response_hash={digest}") from exc

        missing = required_keys - parsed.keys()
        if missing:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
            raise AIParseError(
                f"AI response JSON is missing required keys: {sorted(missing)}. "
                f"response_hash={digest}"
            )

        return parsed

    @classmethod
    def _parse_enrichment_output(cls, raw: dict[str, Any]) -> AIEnrichmentOutput:
        """Parse and validate the structured single-call enrichment payload."""
        parsed = cls._parse_json(
            raw,
            required_keys={
                "summary_tr",
                "summary_en",
                "sentiment_score",
                "category",
                "importance",
                "confidence",
            },
        )
        try:
            return AIEnrichmentOutput.model_validate(parsed)
        except PydanticValidationError as exc:
            raise AIParseError(f"AI enrichment JSON failed schema validation: {exc}") from exc

    @classmethod
    def _parse_extraction_output(
        cls, raw: dict[str, Any], extraction_type: str
    ) -> ExtractionParseOutput:
        """Parse and validate the structured single-call extraction payload.

        Steps:
          1. Parse the AI JSON text and verify required keys are present.
          2. Validate the top-level shape against ExtractionParseOutput.
          3. Validate the nested ``fields`` dict against the type-specific
             Pydantic model (extra="forbid" rejects any unknown keys).
          4. Dump the validated fields model back to a plain dict so the
             caller always receives canonical Python types.

        Raises:
            AIParseError: On any parse or schema validation failure.
        """
        parsed = cls._parse_json(raw, required_keys={"fields", "confidence"})
        try:
            parse_output = ExtractionParseOutput.model_validate(parsed)
        except PydanticValidationError as exc:
            raise AIParseError(f"AI extraction JSON failed shape validation: {exc}") from exc

        fields_model_cls = EXTRACTION_FIELDS_MODELS[extraction_type]
        try:
            validated_fields = fields_model_cls.model_validate(parse_output.fields)
        except PydanticValidationError as exc:
            raise AIParseError(
                f"AI extraction fields failed {extraction_type} schema validation: {exc}"
            ) from exc

        # Replace raw fields dict with the validated (and serialized) version so
        # unknown keys that slipped through are gone, and types are canonical.
        return ExtractionParseOutput(
            fields=validated_fields.model_dump(),
            evidence=parse_output.evidence,
            confidence=parse_output.confidence,
        )


# ---------------------------------------------------------------------------
# Factory helpers (used by the worker to build clients from settings)
# ---------------------------------------------------------------------------


def build_anthropic_client(api_key: str | None) -> AsyncAnthropic | None:
    """Return an AsyncAnthropic instance if api_key is set, else None."""
    if not api_key:
        return None
    return AsyncAnthropic(api_key=api_key)


def build_enricher_from_settings() -> AIEnricher:
    """Construct an AIEnricher from the current application settings.

    Convenience factory used by the Celery worker so client construction
    happens once per task invocation, not at import time.
    """
    from app.config import get_settings

    settings = get_settings()
    return AIEnricher(
        anthropic_client=build_anthropic_client(settings.ANTHROPIC_API_KEY),
        primary_model=settings.AI_PRIMARY_MODEL,
        failover_model=settings.AI_FAILOVER_MODEL,
    )


def _get_call_timestamp_ms() -> int:
    """Return the current time as integer milliseconds since epoch.

    Used for duration_ms logging inside the worker.
    """
    return int(time.monotonic() * 1000)
