"""Token-to-USD cost calculator for AI provider pricing.

Pricing constants reflect Anthropic public pricing as of May 2026.
Update the constants (and bump a new version comment) whenever pricing changes;
do not silently overwrite -- cost history in DB must remain interpretable.
"""

# Claude Haiku 4.5 pricing (claude-haiku-4-5-20251001)
# Source: https://www.anthropic.com/pricing (verified May 2026)
HAIKU_INPUT_COST_PER_MTOK: float = 0.80  # USD per million input tokens
HAIKU_OUTPUT_COST_PER_MTOK: float = 4.00  # USD per million output tokens


def calculate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    """Return the total cost in USD for a single Anthropic API call.

    Args:
        input_tokens:  Number of input (prompt) tokens consumed.
        output_tokens: Number of output (completion) tokens consumed.

    Returns:
        Total cost in USD, rounded to 6 decimal places.
    """
    input_cost = (input_tokens / 1_000_000) * HAIKU_INPUT_COST_PER_MTOK
    output_cost = (output_tokens / 1_000_000) * HAIKU_OUTPUT_COST_PER_MTOK
    return round(input_cost + output_cost, 6)
