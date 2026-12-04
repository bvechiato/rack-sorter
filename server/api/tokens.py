"""Opaque, revocable session tokens.

Tokens are generated with the OS CSPRNG and only their SHA-256 digest is stored.
The prefix makes them recognisable in logs and leaves room for a future format
rotation; it is not a secret.
"""

import hashlib
import secrets

TOKEN_PREFIX = "rs_"
# 160 bits of entropy: OWASP ASVS V7.2.3 requires >=128 bits for a reference
# session token; the Session Management Cheat Sheet prefers 160 or more.
TOKEN_BYTES = 20


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
