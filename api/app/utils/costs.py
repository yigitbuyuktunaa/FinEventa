"""Token-to-USD cost calculator for AI provider pricing.

Pricing constants reflect public provider pricing as of May 2026.
Update the constants (and bump a new version comment) whenever pricing changes;
do not silently overwrite, cost history in DB must remain interpretable.
"""

# Claude Haiku 4.5 pricing (claude-haiku-4-5-20251001)
# Source: https://www.anthropic.com/pricing (verified May 2026)
HAIKU_INPUT_COST_PER_MTOK: float = 0.80  # USD per million input tokens
HAIKU_OUTPUT_COST_PER_MTOK: float = 4.00  # USD per million output tokens

# Claude Sonnet 4.6 pricing (claude-sonnet-4-6)
# Source: https://www.anthropic.com/claude/sonnet (verified May 2026, unchanged from 4.5)
SONNET_4_6_INPUT_COST_PER_MTOK: float = 3.00
SONNET_4_6_OUTPUT_COST_PER_MTOK: float = 15.00

# GPT-4o mini pricing (gpt-4o-mini)
# Source: https://openai.com/api/pricing/ (verified May 2026)
GPT_4O_MINI_INPUT_COST_PER_MTOK: float = 0.15
GPT_4O_MINI_OUTPUT_COST_PER_MTOK: float = 0.60

# Model identifier to (input_per_mtok, output_per_mtok) lookup.
# Add new entries here when onboarding a new model; never branch on model
# names inside business logic.
MODEL_PRICING_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5-20251001": (HAIKU_INPUT_COST_PER_MTOK, HAIKU_OUTPUT_COST_PER_MTOK),
    "claude-sonnet-4-6": (SONNET_4_6_INPUT_COST_PER_MTOK, SONNET_4_6_OUTPUT_COST_PER_MTOK),
    "gpt-4o-mini": (GPT_4O_MINI_INPUT_COST_PER_MTOK, GPT_4O_MINI_OUTPUT_COST_PER_MTOK),
}

DEFAULT_MODEL: str = "claude-haiku-4-5-20251001"


def calculate_cost_usd(
    input_tokens: int,
    output_tokens: int,
    model: str = DEFAULT_MODEL,
) -> float:
    """Return the total cost in USD for a single AI provider call.

    Args:
        input_tokens:  Number of input (prompt) tokens consumed.
        output_tokens: Number of output (completion) tokens consumed.
        model:         Model identifier. Must be present in MODEL_PRICING_PER_MTOK.

    Returns:
        Total cost in USD, rounded to 6 decimal places.

    Raises:
        ValueError: When the model is not registered in the pricing table.
    """
    if model not in MODEL_PRICING_PER_MTOK:
        raise ValueError(f"Unknown model '{model}'. Register pricing in MODEL_PRICING_PER_MTOK.")
    input_per_mtok, output_per_mtok = MODEL_PRICING_PER_MTOK[model]
    input_cost = (input_tokens / 1_000_000) * input_per_mtok
    output_cost = (output_tokens / 1_000_000) * output_per_mtok
    return round(input_cost + output_cost, 6)
