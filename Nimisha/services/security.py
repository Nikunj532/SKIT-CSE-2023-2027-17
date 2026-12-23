"""
Security & Authentication Utilities for Adhikar Setu (Task 6: User Data Stays Protected).

Provides:
- Safe .env loading via python-dotenv when available.
- Salted PBKDF2-HMAC-SHA256 password hashing (with backward compatibility for
  legacy unsalted SHA-256 demo hashes).
- Signed HS256 JWT token creation and verification (using stdlib hmac/hashlib so
  it has zero mandatory third-party dependency overhead).
- Constant-time secret comparison for API keys.
- FastAPI authentication & profile ownership enforcement dependencies.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger("adhikar_setu.security")


def load_environment() -> None:
    """Safely load environment variables from a local .env file if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(override=False)
    except ImportError:
        pass


load_environment()

# Ephemeral per-process fallback secret only used when AUTH_SECRET_KEY is not configured.
_EPHEMERAL_DEV_SECRET = secrets.token_hex(32)
_WARNED_EPHEMERAL = False

_bearer_scheme = HTTPBearer(auto_error=False)


def _get_auth_secret() -> str:
    """Return signing secret from AUTH_SECRET_KEY (or SECRET_KEY) env var."""
    global _WARNED_EPHEMERAL
    secret = (
        os.getenv("AUTH_SECRET_KEY", "").strip()
        or os.getenv("SECRET_KEY", "").strip()
    )
    if secret:
        return secret

    if not _WARNED_EPHEMERAL:
        logger.warning(
            "AUTH_SECRET_KEY is not set; using an ephemeral development signing secret. "
            "Configure AUTH_SECRET_KEY in .env for persistent sessions."
        )
        _WARNED_EPHEMERAL = True
    return _EPHEMERAL_DEV_SECRET


def get_token_expiry_seconds() -> int:
    """Return configured access token lifetime in seconds (default 24 hours)."""
    try:
        minutes = int(os.getenv("AUTH_TOKEN_EXPIRE_MINUTES", "1440"))
        return max(60, minutes * 60)
    except ValueError:
        return 1440 * 60


def is_strict_auth_required() -> bool:
    """
    Returns True when AUTH_REQUIRE_LOGIN is enabled to enforce mandatory
    authentication on all profile and personalized recommendation routes.
    """
    return os.getenv("AUTH_REQUIRE_LOGIN", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


# ---------------------------------------------------------------------------
# Password Hashing (Salted PBKDF2-HMAC-SHA256)
# ---------------------------------------------------------------------------

_PBKDF2_PREFIX = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 100_000


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.strip().encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ITERATIONS,
    )
    return f"{_PBKDF2_PREFIX}${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """
    Verify a plaintext password against a stored PBKDF2 hash (or legacy raw SHA-256 hex digest).
    Uses constant-time comparison to prevent timing side-channel attacks.
    """
    cleaned = plain_password.strip()
    if not stored_hash:
        return False

    if stored_hash.startswith(f"{_PBKDF2_PREFIX}$"):
        parts = stored_hash.split("$")
        if len(parts) != 4:
            return False
        _, iter_str, salt, expected_hex = parts
        try:
            iterations = int(iter_str)
        except ValueError:
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            cleaned.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)

    # Legacy compatibility for pre-seeded SHA-256 hashes
    legacy_digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy_digest, stored_hash)


# ---------------------------------------------------------------------------
# Signed Access Tokens (HS256 JWT format)
# ---------------------------------------------------------------------------


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def create_access_token(
    user_id: str,
    email: str,
    name: str,
    expires_in_seconds: Optional[int] = None,
) -> str:
    """Create a signed HS256 JWT token for an authenticated citizen."""
    now = int(time.time())
    ttl = expires_in_seconds if expires_in_seconds is not None else get_token_expiry_seconds()

    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "email": email,
        "name": name,
        "iat": now,
        "exp": now + ttl,
    }

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    sig = hmac.new(
        _get_auth_secret().encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    sig_b64 = _b64url_encode(sig)
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def verify_access_token(token: str) -> Dict[str, Any]:
    """
    Validate an HS256 JWT signature and expiration.
    Raises ValueError on malformed, tampered, or expired tokens.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token structure.")

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    expected_sig = hmac.new(
        _get_auth_secret().encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()

    try:
        actual_sig = _b64url_decode(sig_b64)
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed token encoding.") from exc

    if header.get("alg") != "HS256":
        raise ValueError("Unsupported token algorithm.")

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise ValueError("Invalid token signature.")

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or int(time.time()) > int(exp):
        raise ValueError("Token has expired.")

    if not payload.get("sub"):
        raise ValueError("Token subject missing.")

    return payload


def verify_api_key_constant_time(provided_key: Optional[str], expected_key: str) -> bool:
    """Compare API keys using constant-time digest comparison."""
    if not expected_key or not provided_key:
        return False
    return hmac.compare_digest(provided_key.strip(), expected_key.strip())


# ---------------------------------------------------------------------------
# FastAPI Authentication & Ownership Dependencies
# ---------------------------------------------------------------------------


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
) -> Dict[str, Any]:
    """Strict FastAPI dependency requiring a valid Bearer access token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Provide a valid Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return verify_access_token(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired authentication token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def get_optional_or_configured_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
) -> Optional[Dict[str, Any]]:
    """
    Hybrid security dependency:
    - If a Bearer token is supplied, always validates it strictly (401 on invalid/expired).
    - If AUTH_REQUIRE_LOGIN=true, requires a valid Bearer token (401 when omitted).
    - Otherwise returns None for anonymous/guest requests while still protecting
      any owned citizen profiles via ensure_profile_access().
    """
    if credentials is not None:
        return get_current_user(credentials)

    if is_strict_auth_required():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Provide a valid Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return None


def ensure_profile_access(
    profile_owner_id: Optional[str],
    current_user: Optional[Dict[str, Any]],
) -> None:
    """
    Enforces ownership checks on citizen profiles and personalized recommendations.
    - Owned profiles require authentication and matching user_id (`sub`).
    """
    if not profile_owner_id:
        return

    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to access this protected citizen profile.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if current_user.get("sub") != profile_owner_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: you do not have permission to access this citizen profile.",
        )
