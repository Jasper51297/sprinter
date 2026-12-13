"""Random tokens, ids and recovery codes, and how the server stores them.

- **Session tokens and link tokens**: 32 random bytes as URL-safe base64 (43 characters, 256
  bits). The server stores only their SHA-256 (hex): a token is long and random enough that a
  fast hash cannot be reversed or guessed.
- **Ids** of accounts, passkeys, sessions and links: 16 random bytes as URL-safe base64 (22
  characters). They name things in URLs and lists; they grant nothing.
- **Recovery codes**: ``RECOVERY_CODES`` codes of 12 characters from a 31-letter alphabet without
  look-alikes (no ``0 1 i l o``), shown as ``xxxx-xxxx-xxxx`` (about 59 bits each). They are
  stored as scrypt hashes (``hashlib.scrypt``, n = 2^14, r = 8, p = 1, 32 bytes) with one random
  16-byte salt per set, so a copy of the database does not reveal them. Capitals, spaces and
  hyphens in a typed code are ignored.
"""

from __future__ import annotations

import hashlib
import secrets

from sprinter_contracts.account import RECOVERY_CODES

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH = 12
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_id() -> str:
    return secrets.token_urlsafe(16)


def new_salt() -> bytes:
    return secrets.token_bytes(16)


def new_recovery_codes(count: int = RECOVERY_CODES) -> list[str]:
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        codes.append(f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}")
    return codes


def normalise_code(code: str) -> str:
    return code.replace("-", "").replace(" ", "").lower()


def hash_code(code: str, salt: bytes) -> bytes:
    """The scrypt hash of a (normalised) recovery code."""
    return hashlib.scrypt(
        normalise_code(code).encode("ascii", "replace"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=32,
    )
