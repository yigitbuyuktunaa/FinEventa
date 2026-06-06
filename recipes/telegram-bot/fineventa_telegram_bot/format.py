"""Filing-to-Telegram message formatter.

Pure function: no network calls, no side effects. HTML-escapes all
user-derived text so that subjects containing <, >, or & cannot break
Telegram's HTML parse_mode.
"""

from __future__ import annotations

import html
from datetime import UTC, datetime

from fineventa.models import Filing

# Telegram HTML parse_mode supports: <b>, <i>, <u>, <s>, <a href="...">, <code>, <pre>.
# No em-dash anywhere in the template.


def _fmt_dt(dt: datetime) -> str:
    """Format a datetime as a short UTC string for display."""
    utc = dt.astimezone(UTC)
    return utc.strftime("%Y-%m-%d %H:%M UTC")


def format_filing(filing: Filing) -> str:
    """Convert a Filing object to a Telegram HTML message string.

    Rules:
    - ticker is shown when present, otherwise source is used as the header label.
    - subject and any free-text fields are HTML-escaped.
    - The "View filing" link is only included when source_url is non-empty.
    - No em-dash anywhere.
    """
    label = html.escape(filing.ticker or filing.source)
    source = html.escape(filing.source)
    subject = html.escape(filing.subject or "(no subject)")
    status = html.escape(filing.enrichment_status)
    published = _fmt_dt(filing.published_at)

    lines = [
        f"[Fineventa] <b>{label}</b> ({source})",
        f"{subject}",
        f"Published: {published}",
        f"Status: {status}",
    ]

    if filing.source_url:
        url = filing.source_url  # URLs must not be escaped (httpx validates them)
        lines.append(f'<a href="{url}">View filing</a>')

    return "\n".join(lines)
