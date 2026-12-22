"""
Jarvis Guardian control plane — cryptographic primitives (stdlib only).

Password hashing (PBKDF2/SHA-256), token/api-key generation and hashing.
No DB access here — repositories/services own persistence.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

# ── Passwords ────────────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 400_000)
    return f"pbkdf2:sha256:{salt}:{dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, _, salt, dk_hex = stored.split(":", 3)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 400_000)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


# ── Tokens & API keys ─────────────────────────────────────────────────────────

def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_key() -> str:
    return "jgk_" + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
