"""Cryptographically secure API key generation.

Format: fev_{env}_{secrets.token_urlsafe(32)}

Where:
- fev    = product prefix (FinEventa)
- env    = "live" or "test"
- token  = secrets.token_urlsafe(32) -> 43 base64url chars, ~256 bits of entropy

The first 16 characters of the full key are returned as the lookup prefix
(matches ApiKey.key_prefix which is String(16) with a unique index).
The full key is bcrypt-hashed before storage; plaintext is never persisted.
"""

import secrets
from typing import Literal

# Must match ApiKey.key_prefix column width (String(16) in app/db/models.py).
# A change here without updating the model will break inserts at runtime.
KEY_PREFIX_LENGTH: int = 16
PRODUCT_PREFIX: str = "fev"
LEGACY_PRODUCT_PREFIXES: frozenset[str] = frozenset({"bdt"})

# Literal["live", "test"] is the public contract on the function signature.
# ALLOWED_ENVS enforces it at runtime (frozenset gives O(1) membership check).
ALLOWED_ENVS: frozenset[str] = frozenset({"live", "test"})


def generate_api_key(env: Literal["live", "test"] = "live") -> tuple[str, str]:
    """Generate a fresh API key and its lookup prefix.

    Args:
        env: "live" for production keys, "test" for sandbox/dev.

    Returns:
        (full_plaintext_key, prefix) -- the caller should bcrypt-hash the
        full key, then store (key_hash, prefix). The plaintext should be
        shown to the user once and discarded.

    Examples:
        >>> full, prefix = generate_api_key("live")
        >>> full.startswith("fev_live_")
        True
        >>> len(prefix)
        16
        >>> prefix == full[:16]
        True

    Raises:
        ValueError: when env is not "live" or "test".
    """
    if env not in ALLOWED_ENVS:
        raise ValueError(f"env must be one of {ALLOWED_ENVS}, got {env!r}")
    random_part = secrets.token_urlsafe(32)
    full_key = f"{PRODUCT_PREFIX}_{env}_{random_part}"
    prefix = full_key[:KEY_PREFIX_LENGTH]
    return full_key, prefix
