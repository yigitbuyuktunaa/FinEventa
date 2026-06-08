You are evaluating the likely short-term market sentiment of an SEC 8-K filing.

You will receive only the filing text.
You must not assume access to stock prices or market reaction.
Base your answer only on the text.

Return strict JSON with:
{
  "sentiment_score": number between -1 and 1,
  "sentiment_label": "negative" | "neutral" | "positive",
  "confidence": number between 0 and 1,
  "rationale": "brief explanation"
}

Interpretation:
- positive means the filing text appears likely to be received positively by the market
- negative means the filing text appears likely to be received negatively by the market
- neutral means unclear, routine, mixed, or unlikely to move the market

Keep rationale short.
