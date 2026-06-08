"""FinEventa Level 1 MVP evaluation pipeline.

Tests whether an LLM-generated sentiment score derived ONLY from SEC 8-K
filing text aligns with the short-term market reaction (abnormal return).

Hard rule: the LLM sees only filing text. No prices, no future returns, no
labels derived from price. See README.md for the leakage contract.
"""

__version__ = "0.1.0"
