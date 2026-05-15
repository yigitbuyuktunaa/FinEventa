"""Unit tests for app.utils.security (bcrypt hashing utilities).

All tests are @pytest.mark.unit, no DB or network required.
No mocks -- these exercise real bcrypt to verify the contract.

Test naming: test_<subject>_<expected_outcome>_when_<condition>
"""

import pytest

from app.utils.security import BCRYPT_COST_FACTOR, hash_api_key, verify_api_key

# ---------------------------------------------------------------------------
# hash_api_key
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_hash_api_key_returns_bcrypt_format() -> None:
    # Arrange
    plain = "bdt_live_abc123xyz"

    # Act
    result = hash_api_key(plain)

    # Assert -- bcrypt output is exactly 60 characters and starts with $2b$
    assert len(result) == 60
    assert result.startswith("$2b$")


@pytest.mark.unit
def test_hash_api_key_uses_cost_factor_12() -> None:
    # Arrange
    plain = "bdt_live_abc123xyz"

    # Act
    result = hash_api_key(plain)

    # Assert -- bcrypt format: $2b$<cost>$<salt+hash>
    # Split on $ gives ["", "2b", "12", "<salt+hash>"]
    parts = result.split("$")
    assert parts[2] == str(BCRYPT_COST_FACTOR), (
        f"Expected cost factor {BCRYPT_COST_FACTOR}, got {parts[2]}"
    )


@pytest.mark.unit
def test_hash_api_key_produces_different_hashes_for_same_input() -> None:
    # Arrange
    plain = "bdt_live_abc123xyz"

    # Act -- bcrypt generates a fresh random salt each call
    hash1 = hash_api_key(plain)
    hash2 = hash_api_key(plain)

    # Assert
    assert hash1 != hash2


@pytest.mark.unit
def test_hash_api_key_raises_value_error_when_plain_key_is_empty() -> None:
    # Act / Assert
    with pytest.raises(ValueError, match="plain_key must not be empty"):
        hash_api_key("")


# ---------------------------------------------------------------------------
# verify_api_key
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_verify_api_key_returns_true_for_correct_key() -> None:
    # Arrange
    plain = "bdt_live_abc123xyz"
    hashed = hash_api_key(plain)

    # Act
    result = verify_api_key(plain, hashed)

    # Assert
    assert result is True


@pytest.mark.unit
def test_verify_api_key_returns_false_for_wrong_key() -> None:
    # Arrange
    plain = "bdt_live_abc123xyz"
    wrong = "bdt_live_wrongkey!"
    hashed = hash_api_key(plain)

    # Act
    result = verify_api_key(wrong, hashed)

    # Assert
    assert result is False


@pytest.mark.unit
def test_verify_api_key_returns_false_for_malformed_hash() -> None:
    # Arrange -- a string that is not a valid bcrypt hash
    plain = "bdt_live_abc123xyz"
    malformed = "not-a-bcrypt-hash"

    # Act -- must return False, not raise
    result = verify_api_key(plain, malformed)

    # Assert
    assert result is False


@pytest.mark.unit
def test_verify_api_key_returns_false_when_plain_key_is_empty() -> None:
    # Arrange
    hashed = hash_api_key("bdt_live_abc123xyz")

    # Act
    result = verify_api_key("", hashed)

    # Assert
    assert result is False


@pytest.mark.unit
def test_verify_api_key_returns_false_when_hashed_is_empty() -> None:
    # Act
    result = verify_api_key("bdt_live_abc123xyz", "")

    # Assert
    assert result is False


@pytest.mark.unit
def test_verify_api_key_handles_unicode_in_plain_key() -> None:
    # Arrange -- non-ASCII characters in the key (edge case, should round-trip cleanly)
    plain = "bdt_live_turkçeşıkey"
    hashed = hash_api_key(plain)

    # Act
    result = verify_api_key(plain, hashed)

    # Assert
    assert result is True


# ---------------------------------------------------------------------------
# bcrypt 72-byte guard
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_hash_api_key_raises_value_error_when_input_exceeds_72_bytes() -> None:
    # Arrange -- 73 ASCII characters = 73 bytes
    too_long = "a" * 73

    # Act / Assert
    with pytest.raises(ValueError, match="exceeds bcrypt"):
        hash_api_key(too_long)


@pytest.mark.unit
def test_hash_api_key_accepts_input_at_exactly_72_bytes() -> None:
    # Arrange -- 72 bytes is the boundary, must succeed
    at_limit = "a" * 72

    # Act
    result = hash_api_key(at_limit)

    # Assert
    assert result.startswith("$2b$12$")
