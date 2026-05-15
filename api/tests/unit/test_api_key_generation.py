"""Unit tests for app.utils.api_key_generation.

All tests are @pytest.mark.unit, no DB or network required.

Test naming: test_<subject>_<expected_outcome>_when_<condition>
"""

import re

import pytest

from app.utils.api_key_generation import (
    KEY_PREFIX_LENGTH,
    PRODUCT_PREFIX,
    generate_api_key,
)

# Minimum expected full key length:
# "bdt_live_" (9 chars) + secrets.token_urlsafe(32) output (43 chars) = 52 chars
_MIN_FULL_KEY_LENGTH = 50

# URL-safe base64 alphabet plus underscores (token_urlsafe output) and the
# literal underscores in the "bdt_live_" / "bdt_test_" prefix segments.
_URL_SAFE_PATTERN = re.compile(r"^[A-Za-z0-9_\-]+$")


# ---------------------------------------------------------------------------
# default env
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generate_api_key_default_env_is_live() -> None:
    # Act -- call with no arguments
    full, _ = generate_api_key()

    # Assert
    assert "_live_" in full


# ---------------------------------------------------------------------------
# key structure
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generate_api_key_starts_with_bdt_live_prefix() -> None:
    # Act
    full, _ = generate_api_key("live")

    # Assert
    assert full.startswith(f"{PRODUCT_PREFIX}_live_")


@pytest.mark.unit
def test_generate_api_key_starts_with_bdt_test_prefix_when_env_is_test() -> None:
    # Act
    full, _ = generate_api_key("test")

    # Assert
    assert full.startswith(f"{PRODUCT_PREFIX}_test_")


@pytest.mark.unit
def test_generate_api_key_prefix_length_is_16() -> None:
    # Act
    _, prefix = generate_api_key("live")

    # Assert
    assert len(prefix) == KEY_PREFIX_LENGTH


@pytest.mark.unit
def test_generate_api_key_prefix_matches_first_16_chars_of_full_key() -> None:
    # Act
    full, prefix = generate_api_key("live")

    # Assert
    assert prefix == full[:KEY_PREFIX_LENGTH]


@pytest.mark.unit
def test_generate_api_key_full_key_has_at_least_50_chars() -> None:
    # Act
    full, _ = generate_api_key("live")

    # Assert
    assert len(full) >= _MIN_FULL_KEY_LENGTH, (
        f"Expected >= {_MIN_FULL_KEY_LENGTH} chars, got {len(full)}"
    )


# ---------------------------------------------------------------------------
# error handling
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generate_api_key_raises_value_error_for_invalid_env() -> None:
    # Act / Assert -- several common wrong values
    for bad_env in ("production", "dev", "", "LIVE", "TEST"):
        with pytest.raises(ValueError, match="env must be one of"):
            generate_api_key(bad_env)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# uniqueness and entropy
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generate_api_key_produces_unique_keys() -> None:
    # Arrange
    seen: set[str] = set()
    iterations = 1000

    # Act
    for _ in range(iterations):
        full, _ = generate_api_key("live")
        seen.add(full)

    # Assert -- every generated key must be unique
    assert len(seen) == iterations


@pytest.mark.unit
def test_generate_api_key_full_key_uses_only_url_safe_chars() -> None:
    # Act
    full, _ = generate_api_key("live")

    # Assert -- only base64url chars + underscores (from the bdt_env_ prefix)
    assert _URL_SAFE_PATTERN.match(full), f"Key contains non-URL-safe characters: {full!r}"


@pytest.mark.unit
def test_generate_api_key_random_part_provides_at_least_200_bits_entropy() -> None:
    # secrets.token_urlsafe(32) produces ceil(32 * 8 / 6) * 6 = 256 bits of
    # entropy encoded in ~43 base64url characters (each char carries ~6 bits).
    # We smoke-check the length of the random segment rather than computing
    # actual entropy (which would require statistical analysis).

    # Act
    full, _ = generate_api_key("live")

    # The random part follows "bdt_live_" (9 chars) or "bdt_test_" (9 chars).
    random_part = full[len(f"{PRODUCT_PREFIX}_live_") :]

    # 43 base64url chars * 6 bits/char = 258 bits >= 200 bits
    bits_of_entropy = len(random_part) * 6

    # Assert
    assert bits_of_entropy >= 200, (
        f"Expected >= 200 bits entropy, got {bits_of_entropy} "
        f"(random_part length={len(random_part)})"
    )
