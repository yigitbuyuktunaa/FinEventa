"""Data loaders for the analysis notebook recipe.

Three public loaders read the bundled sample CSV fixtures:
  load_sample_filings    -- filings metadata
  load_sample_reactions  -- abnormal return data per filing
  load_sample_extractions -- AI-extracted typed fields per filing

build_dataset joins the three frames into one analysis frame.

fetch_live_filings, fetch_historical_context, fetch_extraction are thin
httpx helpers for pointing the notebook at a live FinEventa instance.
They are import-safe and network-free in tests; they are NOT exercised
by the CI test suite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

# Default data directory: <package-root>/data/
_DATA_DIR = Path(__file__).parent.parent / "data"

# Column names used consistently across frames and in build_dataset.
_FILING_ID_COL = "filing_id"
_NOTIF_ID_COL = "notification_id"


def load_sample_filings(data_dir: Path | None = None) -> pd.DataFrame:
    """Load the bundled filings CSV into a DataFrame.

    Parameters
    ----------
    data_dir:
        Directory that contains ``filings.csv``.
        Defaults to the package's bundled ``data/`` directory.

    Returns
    -------
    pd.DataFrame with columns:
        filing_id, ticker, source, category, event_subtype,
        published_at (parsed as datetime), filing_type
    """
    path = (data_dir or _DATA_DIR) / "filings.csv"
    df = pd.read_csv(path, parse_dates=["published_at"])
    return df


def load_sample_reactions(data_dir: Path | None = None) -> pd.DataFrame:
    """Load the bundled reactions CSV into a DataFrame.

    Parameters
    ----------
    data_dir:
        Directory that contains ``reactions.csv``.
        Defaults to the package's bundled ``data/`` directory.

    Returns
    -------
    pd.DataFrame with columns:
        notification_id, status, benchmark,
        abnormal_return_0_1, abnormal_return_0_0,
        event_date, prev_trading_date, next_trading_date
    """
    path = (data_dir or _DATA_DIR) / "reactions.csv"
    date_cols = ["event_date", "prev_trading_date", "next_trading_date"]
    df = pd.read_csv(path, parse_dates=date_cols)
    return df


def load_sample_extractions(data_dir: Path | None = None) -> pd.DataFrame:
    """Load the bundled extractions CSV into a DataFrame.

    Parameters
    ----------
    data_dir:
        Directory that contains ``extractions.csv``.
        Defaults to the package's bundled ``data/`` directory.

    Returns
    -------
    pd.DataFrame with columns:
        notification_id, status, extraction_type, fields (raw JSON string),
        confidence_score
    """
    path = (data_dir or _DATA_DIR) / "extractions.csv"
    df = pd.read_csv(path)
    return df


def _parse_fields_json(raw: object) -> dict[str, Any]:
    """Parse the ``fields`` column value into a dict, returning empty dict on failure."""
    if pd.isna(raw) or raw == "":
        return {}
    try:
        result: dict[str, Any] = json.loads(str(raw))
        return result
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}


def build_dataset(
    filings: pd.DataFrame | None = None,
    reactions: pd.DataFrame | None = None,
    extractions: pd.DataFrame | None = None,
    data_dir: Path | None = None,
) -> pd.DataFrame:
    """Join filings, reactions, and extractions into one analysis frame.

    Loads bundled sample data when frames are not provided.  All three
    frames may be substituted with custom data (e.g. live-fetched frames)
    as long as the expected columns are present.

    Join keys:
        filings.filing_id <-> reactions.notification_id
        filings.filing_id <-> extractions.notification_id

    Returns a DataFrame with columns:
        filing_id, ticker, source, category, event_subtype, published_at,
        filing_type, reaction_status, benchmark,
        abnormal_return_0_1, abnormal_return_0_0,
        event_date, extraction_status, extraction_type,
        confidence_score, amount_per_share, currency
    """
    if filings is None:
        filings = load_sample_filings(data_dir)
    if reactions is None:
        reactions = load_sample_reactions(data_dir)
    if extractions is None:
        extractions = load_sample_extractions(data_dir)

    # Rename reactions join key to filing_id for a uniform merge.
    reactions_renamed = reactions.rename(columns={_NOTIF_ID_COL: _FILING_ID_COL})
    reactions_renamed = reactions_renamed.rename(columns={"status": "reaction_status"})

    extractions_renamed = extractions.rename(columns={_NOTIF_ID_COL: _FILING_ID_COL})
    extractions_renamed = extractions_renamed.rename(columns={"status": "extraction_status"})

    # Flatten the fields JSON column into typed helper columns.
    parsed_fields = extractions_renamed["fields"].apply(_parse_fields_json)
    fields_df = pd.json_normalize(parsed_fields)
    # Only retain the columns that are meaningful for the bundled fixture data.
    # Additional fields remain accessible via the raw ``fields`` column.
    _keep_flat = ["amount_per_share", "currency"]
    for col in _keep_flat:
        if col not in fields_df.columns:
            fields_df[col] = None

    extractions_flat = pd.concat(
        [
            extractions_renamed[
                [_FILING_ID_COL, "extraction_status", "extraction_type", "confidence_score"]
            ],
            fields_df[_keep_flat].reset_index(drop=True),
        ],
        axis=1,
    )

    # Left-join so filings without reactions/extractions still appear.
    reaction_cols = [
        _FILING_ID_COL,
        "reaction_status",
        "benchmark",
        "abnormal_return_0_1",
        "abnormal_return_0_0",
        "event_date",
    ]
    merged = filings.merge(
        reactions_renamed[reaction_cols],
        on=_FILING_ID_COL,
        how="left",
    )
    merged = merged.merge(
        extractions_flat,
        on=_FILING_ID_COL,
        how="left",
    )

    return merged


# ---------------------------------------------------------------------------
# Live-API helpers (optional; not exercised in CI)
# ---------------------------------------------------------------------------


def fetch_live_filings(
    base_url: str,
    api_key: str,
    *,
    limit: int = 100,
) -> pd.DataFrame:
    """Fetch recent filings from a running FinEventa instance.

    Parameters
    ----------
    base_url:
        Root URL of the FinEventa API, e.g. ``http://localhost:8000``.
    api_key:
        Bearer token for the FinEventa API.
    limit:
        Maximum number of filings to fetch (passed as the ``limit`` query param).

    Returns
    -------
    pd.DataFrame with the filing fields returned by GET /v1/filings.
    """
    url = f"{base_url.rstrip('/')}/v1/filings"
    headers = {"Authorization": f"Bearer {api_key}"}
    response = httpx.get(url, headers=headers, params={"limit": limit}, timeout=30.0)
    response.raise_for_status()
    payload = response.json()
    rows: list[dict[str, Any]] = payload.get("data", [])
    return pd.DataFrame(rows)


def fetch_historical_context(
    base_url: str,
    api_key: str,
    filing_id: int | str,
) -> dict[str, Any]:
    """Fetch historical reaction context for a single filing.

    Parameters
    ----------
    base_url:
        Root URL of the FinEventa API.
    api_key:
        Bearer token.
    filing_id:
        The integer filing ID.

    Returns
    -------
    The ``data`` payload from GET /v1/filings/{filing_id}/historical-context.
    """
    url = f"{base_url.rstrip('/')}/v1/filings/{filing_id}/historical-context"
    headers = {"Authorization": f"Bearer {api_key}"}
    response = httpx.get(url, headers=headers, timeout=30.0)
    response.raise_for_status()
    result: dict[str, Any] = response.json().get("data", {})
    return result


def fetch_extraction(
    base_url: str,
    api_key: str,
    filing_id: int | str,
) -> dict[str, Any]:
    """Fetch AI extraction facts for a single filing.

    Parameters
    ----------
    base_url:
        Root URL of the FinEventa API.
    api_key:
        Bearer token.
    filing_id:
        The integer filing ID.

    Returns
    -------
    The ``data`` payload from GET /v1/filings/{filing_id}/extraction.
    """
    url = f"{base_url.rstrip('/')}/v1/filings/{filing_id}/extraction"
    headers = {"Authorization": f"Bearer {api_key}"}
    response = httpx.get(url, headers=headers, timeout=30.0)
    response.raise_for_status()
    result: dict[str, Any] = response.json().get("data", {})
    return result
