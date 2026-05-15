"""bcrypt hashing utilities for API keys.

CLAUDE.md 6.1 dictates cost factor 12. Both functions are constant-time
(bcrypt.checkpw is constant-time by design).

Password hashing (hash_password / verify_password) is intentionally absent --
that arrives in PR #5 with the signup endpoint.
"""

import bcrypt

BCRYPT_COST_FACTOR: int = 12


def hash_api_key(plain_key: str) -> str:
    """Return a bcrypt hash of the plaintext key.

    Cost factor 12 per CLAUDE.md 6.1. Output is the standard 60-char
    bcrypt format string suitable for storage in ApiKey.key_hash
    (String(255) accepts any future algorithm change).

    Args:
        plain_key: The raw API key string to hash.

    Returns:
        A bcrypt hash string in the format "$2b$12$...".

    Raises:
        ValueError: if plain_key is empty.
    """
    if not plain_key:
        raise ValueError("plain_key must not be empty")
    return bcrypt.hashpw(
        plain_key.encode("utf-8"),
        bcrypt.gensalt(rounds=BCRYPT_COST_FACTOR),
    ).decode("utf-8")


def verify_api_key(plain_key: str, hashed: str) -> bool:
    """Constant-time comparison of a plaintext key against its bcrypt hash.

    Returns False on malformed hash rather than raising; the caller
    cannot distinguish between wrong key and corrupted hash, which is
    the correct security posture (no info leak).

    Args:
        plain_key: The raw API key to verify.
        hashed:    The stored bcrypt hash to compare against.

    Returns:
        True if the key matches the hash, False otherwise.
    """
    if not plain_key or not hashed:
        return False
    try:
        return bool(bcrypt.checkpw(plain_key.encode("utf-8"), hashed.encode("utf-8")))
    except (ValueError, TypeError):
        return False
