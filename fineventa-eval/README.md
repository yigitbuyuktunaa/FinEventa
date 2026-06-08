# FinEventa - Level 1 MVP Evaluation Pipeline

A small, self-contained pipeline that tests one question:

> **Does an LLM's sentiment judgement of an SEC 8-K filing, formed from the
> filing text alone, line up with the stock's short-term market reaction?**

This is the **Level 1 MVP** companion to the larger evaluation methodology draft
in the main FinEventa repo (`docs/eval-methodology.md`). It deliberately keeps
things simple so the core idea, and especially the no-leakage rule, can be
verified end to end before any of the heavier machinery is added.

## What it does (and does not) do

It does:

1. Collect SEC EDGAR 8-K filings for a small ticker list.
2. Clean the filing text.
3. Ask an LLM to score sentiment from **text only**.
4. Separately compute the realized [0, +1] abnormal return (stock minus
   benchmark) and turn it into a negative/neutral/positive label.
5. Compare the two and produce metrics and a Markdown report.

It does **not** (yet) implement the Level 2/3 methodology: market-model normal
returns, standardized CAR (SCAR), quadratic weighted kappa, permutation tests,
or robustness windows. Those are left as `TODO` comments and listed under "Next
steps" in the generated report.

## The leakage rule (the whole point)

The evaluation is only valid if the LLM never sees anything that reveals the
market reaction. Concretely:

- The sentiment stage (`src/sentiment_llm.py`) reads **only** the cleaned filing
  text. It never opens the returns file.
- Prices and abnormal returns are computed in a separate stage and stored in
  `data/processed/event_returns.csv`, which is joined to the LLM output only at
  evaluation time, after scoring is done.
- Nothing dated after the filing, no price, no return, no price-derived label,
  ever enters the prompt.

If you change the code, preserve this separation. Breaking it invalidates every
number the pipeline produces.

## Project layout

```
fineventa-eval/
  config/
    tickers.yaml          # ticker universe
    eval_config.yaml      # dates, benchmark, thresholds, SEC user-agent
  prompts/
    sentiment_prompt.md   # the only instruction the LLM receives
  src/
    config.py             # paths, logging, config loading
    collect_filings.py    # stage 1: SEC EDGAR 8-K collection
    clean_filing_text.py  # stage 2: HTML strip + whitespace normalize
    prices.py             # stage 3: event date + abnormal return + label
    sentiment_llm.py      # stage 4: LLM sentiment (text only)
    evaluate.py           # stage 5: metrics, baselines, confusion matrix
    report.py             # stage 6: Markdown report
    run_pipeline.py       # runner (all stages or a subset)
  data/
    raw/                  # filings.csv
    processed/            # filings_clean.csv, event_returns.csv
    outputs/              # ai_sentiment.csv, eval_metrics.json, ...
  reports/
    eval_report.md        # generated report
  requirements.txt
  .env.example
```

## Install

```bash
cd fineventa-eval
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# For a real LLM run, also install one provider:
# pip install anthropic   # or: pip install openai
```

## Environment variables

Copy `.env.example` to `.env` and edit (or just export the vars in your shell):

- `SEC_USER_AGENT` - required by SEC. A descriptive string with your contact
  address, e.g. `"FinEventa research your-email@example.com"`. Replace the
  placeholder before collecting.
- `ANTHROPIC_API_KEY` - optional, enables a real Anthropic run.
- `OPENAI_API_KEY` - optional, enables a real OpenAI run (used only if there is
  no Anthropic key).

Provider precedence: **Anthropic, then OpenAI, then mock.**

## Run in mock mode (no API key, no cost)

Mock mode produces deterministic fake sentiment so you can verify the plumbing.
Results are clearly flagged (`mock_results: true`) and must not be presented as a
real evaluation.

```bash
# Full pipeline with mock sentiment:
python -m src.run_pipeline --mock
```

Or stage by stage:

```bash
python -m src.collect_filings
python -m src.clean_filing_text
python -m src.prices
python -m src.sentiment_llm --mock
python -m src.evaluate
python -m src.report
```

## Run with a real LLM

```bash
export SEC_USER_AGENT="FinEventa research your-email@example.com"
export ANTHROPIC_API_KEY=sk-ant-...        # or OPENAI_API_KEY=sk-...
python -m src.run_pipeline                  # note: no --mock
```

Inspect the intermediate files in `data/` after each stage; every stage writes a
CSV/JSON so you can audit exactly what was passed where.

The final report lands at `reports/eval_report.md`.

## Method in plain English

For each 8-K, the model reads the text and guesses whether the market will take
it well, badly, or shrug (a score in [-1, 1] plus a label). Independently, we
look at how the stock actually moved over the next trading day compared to the
benchmark (SPY). That market-adjusted move is the "abnormal return", and a fixed
threshold turns it into the same three labels. We then measure agreement:
direction accuracy, Spearman correlation (the cleanest, threshold-free metric),
Pearson as a secondary, a 3x3 confusion matrix, and dumb baselines (always
neutral, random) so a positive result has to actually beat chance.

## Known limitations

Abnormal return is a proxy for "true" sentiment, not the thing itself. Daily
data is noisy and loses intraday reaction. Same-day confounding news can move the
price for reasons unrelated to the filing. The MVP sample is small. And LLMs may
have memorized the outcomes of well-known events, so prefer filings after the
model's training cutoff (or treat memorization as an explicit validity threat).
See the generated report and the main-repo methodology draft for the full list.

## License / usage

Research/educational scaffold. Respect SEC fair-access terms (descriptive
User-Agent, modest request rate) and each LLM provider's terms of service.
