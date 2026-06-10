# FinEventa Analysis Notebook

An offline-first quant analysis recipe for FinEventa filing reaction data.
Shows what you can do with abnormal returns, cohort base rates, and AI-extracted
filing facts, all from a Jupyter notebook backed by a testable Python package.

Runs entirely offline on bundled sample CSV fixtures. No API key required
to get started.

---

## What it shows

- Load sample filings, reaction data, and AI-extracted facts.
- Join the three datasets into one analysis frame.
- Compute cohort base-rate statistics (mean abnormal return, percentiles,
  share positive/negative) grouped by event type or category.
- Plot the return distribution and cohort bar charts.
- Summarise dividend per-share signals from AI-extracted facts.

---

## Quickstart (offline, no API needed)

Python 3.12 or later is required. The FinEventa SDK is not yet on PyPI, so
install it from the local path first.

```bash
cd recipes/analysis-notebook

# 1. Install the SDK from the local path.
pip install -e ../../sdk

# 2. Install the recipe with dev tools.
pip install -e ".[dev]"

# 3. Launch the notebook.
jupyter lab notebooks/analysis.ipynb
```

The notebook runs on the bundled sample data in `data/`. No environment
variables are needed.

---

## Run the tests

```bash
pip install -e ../../sdk
pip install -e ".[dev]"
pytest -q
```

Tests are fully offline and network-free.

---

## Point it at your own FinEventa instance

To use live data instead of sample fixtures, set two environment variables
and use the `fetch_live_filings` helper from `fineventa_analysis.load`:

```bash
export FINEVENTA_BASE_URL=http://localhost:8000
export FINEVENTA_API_KEY=fev_live_yourkey
```

Then in the notebook replace `build_dataset()` with:

```python
import os
from fineventa_analysis.load import fetch_live_filings

live_filings = fetch_live_filings(
    os.environ["FINEVENTA_BASE_URL"],
    os.environ["FINEVENTA_API_KEY"],
    limit=200,
)
```

A commented-out code snippet at the bottom of the notebook covers this
pattern in full.

---

## Sample data note

The numbers in `data/` are illustrative sample data created for
demonstration purposes. They are not real market data and must not be
used for investment decisions.

---

## Package layout

```
fineventa_analysis/
    __init__.py   -- package entry point
    load.py       -- CSV loaders and live-API fetch helpers
    stats.py      -- pure statistical aggregation functions
    plots.py      -- matplotlib Figure factories (Agg backend)

data/
    filings.csv     -- ~50 sample filings (SEC + KAP)
    reactions.csv   -- abnormal return data per filing
    extractions.csv -- AI-extracted typed facts per filing

notebooks/
    analysis.ipynb  -- the main notebook

tests/
    test_stats.py    -- deterministic unit tests for stats.py
    test_load.py     -- join-correctness tests for load.py
    test_plots.py    -- smoke tests for plots.py (returns Figure)
    test_notebook.py -- structural validation (nbformat.validate)
```
