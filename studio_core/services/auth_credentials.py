"""Credential hashing and strong local PIN policy."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import re
import unicodedata

_ALGORITHM = "pbkdf2_sha256"
_ITERATIONS = 310_000
_SALT_BYTES = 16
MIN_PIN_LENGTH = 8
MAX_PIN_LENGTH = 20

_COMMON_PINS = {
    "00000000", "11111111", "22222222", "33333333", "44444444",
    "55555555", "66666666", "77777777", "88888888", "99999999",
    "12345678", "87654321", "123456789", "987654321", "01234567",
    "76543210", "12341234", "11223344", "12121212", "10101010",
    "password", "password1", "qwerty12", "qwertyui", "baribudos",
    "magnus123", "luma1234", "admin123", "letmein1",
}


def normalize_pin(pin: str) -> str:
    if not isinstance(pin, str):
        raise ValueError("PIN tem de ser texto.")
    return unicodedata.normalize("NFKC", pin).strip()


def validate_pin(pin: str) -> str:
    value = normalize_pin(pin)
    if len(value) < MIN_PIN_LENGTH:
        raise ValueError(f"O PIN deve ter pelo menos {MIN_PIN_LENGTH} caracteres.")
    if len(value) > MAX_PIN_LENGTH:
        raise ValueError(f"O PIN não pode exceder {MAX_PIN_LENGTH} caracteres.")
    lowered = value.casefold()
    compact = re.sub(r"[^a-z0-9]", "", lowered)
    if lowered in _COMMON_PINS or compact in _COMMON_PINS or any(
        marker in lowered for marker in ("password", "qwerty", "baribudos", "magnus", "luma", "roko", "mila", "tilo")
    ):
        raise ValueError("PIN demasiado comum; escolhe uma combinação não previsível.")
    if len(set(lowered)) == 1:
        raise ValueError("PIN repetitivo; escolhe uma combinação mais forte.")
    for start in range(max(0, len(lowered) - 5)):
        run = lowered[start:start + 6]
        if len(run) == 6 and (
            all(ord(run[index + 1]) - ord(run[index]) == 1 for index in range(5))
            or all(ord(run[index + 1]) - ord(run[index]) == -1 for index in range(5))
        ):
            raise ValueError("PIN sequencial; escolhe uma combinação mais forte.")
    if any(
        len(value) % width == 0 and value == value[:width] * (len(value) // width)
        for width in (1, 2, 3)
    ):
        raise ValueError("PIN repetitivo; escolhe uma combinação mais forte.")
    if len(value) >= 8 and value.isdigit() and len(set(value)) <= 2:
        raise ValueError("PIN numérico demasiado repetitivo.")
    return value


def hash_pin(pin: str) -> str:
    if not isinstance(pin, str) or not pin:
        raise ValueError("PIN must be a non-empty string")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, _ITERATIONS)
    return f"{_ALGORITHM}${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored_value: str) -> bool:
    if not isinstance(pin, str) or not isinstance(stored_value, str):
        return False
    if stored_value.startswith(f"{_ALGORITHM}$"):
        try:
            algorithm, iterations_raw, salt_hex, digest_hex = stored_value.split("$", 3)
            iterations = int(iterations_raw)
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(digest_hex)
            if algorithm != _ALGORITHM or iterations < 100_000 or iterations > 2_000_000:
                return False
            actual = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)
            return hmac.compare_digest(actual, expected)
        except (ValueError, TypeError):
            return False
    return hmac.compare_digest(pin.encode("utf-8"), stored_value.encode("utf-8"))


def is_hashed_pin(value: str) -> bool:
    return isinstance(value, str) and value.startswith(f"{_ALGORITHM}$")
