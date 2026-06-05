"""FinEventa self-host admin CLI.

Entry point: python -m app.cli

Subcommands:
  create-key   -- create a user (if missing) and issue a new API key.
  list-keys    -- list all existing keys (metadata only, no hashes).

This CLI is intended for self-hosters who manage their own instance.
There is no web-based signup endpoint; this is the only way to mint the
first API key after cloning the repo.

Exit codes:
  0  -- success
  1  -- validation error, DB error, or any unexpected failure
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import structlog

from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.users import UserRepository
from app.db.session import AsyncSessionFactory
from app.utils.api_key_generation import generate_api_key
from app.utils.security import hash_api_key

if TYPE_CHECKING:
    pass

logger = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Tier validation -- import the module-level constant so any future tier
# additions to models.py are automatically reflected here without touching
# this file.
# ---------------------------------------------------------------------------
from app.db.models import _TIER_CHECK  # noqa: E402  (module-level after imports)

# Parse the valid tiers out of the CHECK constraint string.
# _TIER_CHECK == "tier IN ('free', 'hobby', 'startup', 'pro', 'enterprise')"
# We extract the quoted words rather than hardcoding, so the CLI stays in sync
# with the DB constraint without a second source of truth.
_VALID_TIERS: frozenset[str] = frozenset(
    word.strip("'") for word in _TIER_CHECK.split("'") if word.strip("'").isalpha()
)

# Default values kept as named constants -- no magic strings scattered below.
_DEFAULT_EMAIL: str = "admin@localhost"
_DEFAULT_TIER: str = "pro"
_DEFAULT_KEY_NAME: str = "default"
_DEFAULT_ENV: str = "live"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _expires_at_from_days(days: int | None) -> datetime | None:
    """Convert an optional expiry-in-days value to an absolute UTC datetime.

    Returns None (never expires) when days is None.
    """
    if days is None:
        return None
    return datetime.now(UTC) + timedelta(days=days)


# ---------------------------------------------------------------------------
# Subcommand: create-key
# ---------------------------------------------------------------------------


async def _create_key(args: argparse.Namespace) -> int:
    """Create (or reuse) a user and issue a new API key.

    Prints the plaintext key exactly once to stdout. The key is hashed
    with bcrypt before storage; the plaintext is never persisted or logged.

    Returns:
        0 on success, 1 on any error.
    """
    tier: str = args.tier
    if tier not in _VALID_TIERS:
        # print() is correct here -- this is a CLI and the user needs to see
        # the error in their terminal, not in a structured log stream.
        print(
            f"ERROR: invalid tier '{tier}'. Valid tiers: {', '.join(sorted(_VALID_TIERS))}",
            file=sys.stderr,
        )
        return 1

    email: str = args.email
    name: str = args.name
    env: str = args.env
    expires_at = _expires_at_from_days(args.expires_days)

    try:
        async with AsyncSessionFactory() as session:
            user_repo = UserRepository(session)
            api_key_repo = ApiKeyRepository(session)

            # Reuse existing user; create one if the email is new.
            user = await user_repo.get_by_email(email)
            if user is None:
                # Self-hosted users authenticate via API key only, not password.
                # A throwaway random password is bcrypt-hashed and stored so the
                # users table constraint (non-null hashed_password) is satisfied.
                # The plaintext is discarded immediately; nobody will ever log in
                # with it and there is no password reset flow in this model.
                throwaway_password = secrets.token_urlsafe(32)
                hashed_pw = hash_api_key(throwaway_password)
                user = await user_repo.create(email=email, hashed_password=hashed_pw)
                logger.info("cli_user_created", email=email)
            else:
                logger.info("cli_user_reused", email=email, user_id=user.id)

            # Generate key and hash. The plaintext is printed to stdout below
            # and then discarded. Only the bcrypt hash reaches the database.
            full_key, prefix = generate_api_key(env)  # type: ignore[arg-type]
            key_hash = hash_api_key(full_key)

            api_key = await api_key_repo.create(
                user_id=user.id,
                key_prefix=prefix,
                key_hash=key_hash,
                name=name,
                tier=tier,
                expires_at=expires_at,
            )

            await session.commit()

            logger.info(
                "cli_api_key_created",
                key_prefix=prefix,
                tier=tier,
                name=name,
                user_id=user.id,
                api_key_id=api_key.id,
            )

    except Exception as exc:
        # Catch-all at the CLI boundary so the user sees a friendly message
        # rather than a raw traceback. The structured log captures the detail.
        logger.error("cli_create_key_failed", error=str(exc))
        print(
            f"ERROR: Could not create API key. Is docker compose up and DATABASE_URL set?\n"
            f"Detail: {exc}",
            file=sys.stderr,
        )
        return 1

    # --- Print the plaintext key to stdout ONCE. ---
    # print() is deliberately used here, not structlog: this is user-facing CLI
    # output meant to be copy-pasted. The CLAUDE.md "no print in production"
    # rule targets application server code; CLIs are the canonical exception.
    # The key must NOT be passed to any logger call (would appear in log files).
    print("")
    print("=== API KEY CREATED ===")
    print("")
    print(f"  Key  : {full_key}")
    print("")
    print("  Store this key now. It will NOT be shown again.")
    print("")
    print(f"  Prefix : {prefix}")
    print(f"  Tier   : {tier}")
    print(f"  Name   : {name}")
    if expires_at is not None:
        print(f"  Expires: {expires_at.strftime('%Y-%m-%d %H:%M UTC')}")
    else:
        print("  Expires: never")
    print("")
    # Auth middleware parses Authorization: Bearer <token> (confirmed in app/middleware/auth.py).
    print("  Example request:")
    print(f'    curl -H "Authorization: Bearer {full_key}" http://localhost:8000/v1/filings/latest')
    print("")

    return 0


# ---------------------------------------------------------------------------
# Subcommand: list-keys
# ---------------------------------------------------------------------------


async def _list_keys(_args: argparse.Namespace) -> int:
    """Print all API keys (metadata only) across all users.

    Key hashes and plaintext are never printed. Only the prefix (first 16
    chars of the original key) is shown, which is safe to display because
    it cannot be used alone to authenticate -- the full key is required.

    Returns:
        0 on success, 1 on any error.
    """
    from sqlalchemy import select

    from app.db.models import ApiKey, User

    try:
        async with AsyncSessionFactory() as session:
            stmt = (
                select(ApiKey, User.email)
                .join(User, ApiKey.user_id == User.id)
                .order_by(ApiKey.created_at.desc())
            )
            result = await session.execute(stmt)
            rows = result.all()
    except Exception as exc:
        logger.error("cli_list_keys_failed", error=str(exc))
        print(
            f"ERROR: Could not list API keys. Is docker compose up and DATABASE_URL set?\n"
            f"Detail: {exc}",
            file=sys.stderr,
        )
        return 1

    if not rows:
        print("No API keys found.")
        return 0

    # Column widths chosen to fit typical values without truncation.
    header = f"{'PREFIX':<16}  {'NAME':<20}  {'TIER':<10}  {'STATUS':<8}  {'CREATED':<20}  EMAIL"
    print(header)
    print("-" * len(header))

    for api_key, user_email in rows:
        created = api_key.created_at.strftime("%Y-%m-%d %H:%M") if api_key.created_at else "unknown"
        print(
            f"{api_key.key_prefix:<16}  "
            f"{api_key.name:<20}  "
            f"{api_key.tier:<10}  "
            f"{api_key.status:<8}  "
            f"{created:<20}  "
            f"{user_email}"
        )

    return 0


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


async def _dispatch(args: argparse.Namespace) -> int:
    """Route parsed args to the correct subcommand handler."""
    if args.command == "create-key":
        return await _create_key(args)
    if args.command == "list-keys":
        return await _list_keys(args)
    # Should be unreachable because argparse required=True enforces a subcommand.
    print(f"ERROR: unknown command '{args.command}'", file=sys.stderr)
    return 1


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    """Construct the top-level argument parser with all subcommands."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="FinEventa self-host admin CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # -- create-key --
    create = sub.add_parser(
        "create-key",
        help="Create a user (if needed) and issue a new API key.",
    )
    create.add_argument(
        "--email",
        default=_DEFAULT_EMAIL,
        help=f"User email address (default: {_DEFAULT_EMAIL}).",
    )
    create.add_argument(
        "--tier",
        default=_DEFAULT_TIER,
        help=f"Key tier. One of: {', '.join(sorted(_VALID_TIERS))}. Default: {_DEFAULT_TIER}.",
    )
    create.add_argument(
        "--name",
        default=_DEFAULT_KEY_NAME,
        help=f"Human-readable label for the key (default: {_DEFAULT_KEY_NAME}).",
    )
    create.add_argument(
        "--env",
        default=_DEFAULT_ENV,
        choices=["live", "test"],
        help="Key environment: live or test (default: live).",
    )
    create.add_argument(
        "--expires-days",
        type=int,
        default=None,
        dest="expires_days",
        metavar="DAYS",
        help="Key expiry in days from now. Omit for a non-expiring key.",
    )

    # -- list-keys --
    sub.add_parser(
        "list-keys",
        help="List all API keys (prefix + metadata). Hashes are never printed.",
    )

    return parser


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Parse args and run the requested subcommand.

    Args:
        argv: Argument list override (defaults to sys.argv[1:]).

    Returns:
        Exit code: 0 on success, 1 on error.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(_dispatch(args))


if __name__ == "__main__":
    raise SystemExit(main())
