"""App-credential primitives (stdlib only) — mirrors jarvis_server's
api-key pattern: the secret is only ever returned once, at creation; only its
hash is persisted."""
from __future__ import annotations

import hashlib
import hmac
import secrets


def new_app_key() -> str:
    """Public identifier — not secret, safe to log/display."""
    return "jgsapp_" + secrets.token_urlsafe(16)


def new_app_secret() -> str:
    """The actual credential — shown once at registration, never again."""
    return "jgssec_" + secrets.token_urlsafe(32)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def verify_secret(secret: str, hashed: str) -> bool:
    return hmac.compare_digest(hash_secret(secret), hashed)
