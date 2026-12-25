"""
Security & Authentication Utilities for Adhikar Setu (Task 6: User Data Stays Protected).

Provides:
- Safe .env loading via python-dotenv when available.
- Production environment detection and strong AUTH_SECRET_KEY validation.
- Salted PBKDF2-HMAC-SHA256 password hashing with bounded iteration validation
  and configurable legacy SHA-256 verification.
- Signed HS256 JWT token creation and strict claim/expiry verification.
- Strict Bearer Authorization header parsing (rejects any non-Bearer scheme).
- Constant-time API-key verification without stripping user-supplied secrets.
- Shared CORS & HTTP security headers middleware helper for all FastAPI entrypoints.
- Login brute-force protection (MongoDB-backed when active, single-process fallback).
"""
import base64
import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Depends, FastAPI, HTTPException, Request, Security, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader

logger = logging.getLogger("adhikar_setu.security")


def load_environment() -> None:
    """Safely load environment variables from a local .env file if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(override=False)
    except ImportError:
        pass


load_environment()

# Ephemeral per-process fallback secret only allowed in non-production environments.
_EPHEMERAL_DEV_SECRET = secrets.token_hex(32)
_WARNED_EPHEMERAL = False

_MIN_SECRET_LENGTH = 32
_PLACEHOLDER_SECRETS = {
    "replace_with_a_strong_random_jwt_secret",
    "replace_with_a_strong_random_secret",
    "changeme",
    "secret",
    "default",
    "your_secret_key",
    "your_jwt_secret",
}

_auth_header_scheme = APIKeyHeader(name="Authorization", auto_error=False)


def is_production_env() -> bool:
    """Returns True when APP_ENV or ENVIRONMENT indicates production."""
    env = (
        os.getenv("APP_ENV", "").strip() or os.getenv("ENVIRONMENT", "").strip()
    ).lower()
    return env in ("production", "prod")


def is_debug_enabled() -> bool:
    """Returns True only in non-production when DEBUG is not explicitly disabled."""
    if is_production_env():
        return False
    return os.getenv("DEBUG", "True").strip().lower() in ("true", "1", "yes", "on")


def is_strict_auth_required() -> bool:
    """
    Returns True when login is mandatory on citizen profile & personalized routes.
    Always True in production regardless of AUTH_REQUIRE_LOGIN.
    """
    if is_production_env():
        return True
    return os.getenv("AUTH_REQUIRE_LOGIN", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def allow_legacy_password_hashes() -> bool:
    """
    Controls whether legacy unsalted SHA-256 demo hashes are accepted on login.
    Defaults to False in production and True in development/testing.
    """
    raw = os.getenv("ALLOW_LEGACY_PASSWORD_HASHES", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return not is_production_env()


def _is_weak_secret(secret: str) -> bool:
    return (
        not secret
        or len(secret) < _MIN_SECRET_LENGTH
        or secret.lower() in _PLACEHOLDER_SECRETS
    )


def validate_production_security_config() -> str:
    """
    Validates AUTH_SECRET_KEY in production.
    Raises RuntimeError if missing, placeholder, or shorter than 32 characters.
    """
    secret = (
        os.getenv("AUTH_SECRET_KEY", "").strip()
        or os.getenv("SECRET_KEY", "").strip()
    )
    if _is_weak_secret(secret):
        raise RuntimeError(
            "Invalid production AUTH_SECRET_KEY: must be configured with a non-placeholder "
            f"secret of at least {_MIN_SECRET_LENGTH} characters."
        )
    return secret


def _get_auth_secret() -> str:
    """Return signing secret from env, failing closed in production when weak/missing."""
    global _WARNED_EPHEMERAL

    if is_production_env():
        return validate_production_security_config()

    secret = (
        os.getenv("AUTH_SECRET_KEY", "").strip()
        or os.getenv("SECRET_KEY", "").strip()
    )
    if secret:
        if _is_weak_secret(secret):
            logger.warning(
                "Configured AUTH_SECRET_KEY is weak or shorter than %d characters.",
                _MIN_SECRET_LENGTH,
            )
        return secret

    if not _WARNED_EPHEMERAL:
        logger.warning(
            "AUTH_SECRET_KEY is not set; using an ephemeral development signing secret. "
            "Configure AUTH_SECRET_KEY in .env for persistent sessions."
        )
        _WARNED_EPHEMERAL = True
    return _EPHEMERAL_DEV_SECRET


def get_token_expiry_seconds() -> int:
    """Return configured access token lifetime in seconds (default 24 hours, min 60s)."""
    try:
        minutes = int(os.getenv("AUTH_TOKEN_EXPIRE_MINUTES", "1440"))
        return max(60, minutes * 60)
    except ValueError:
        return 1440 * 60


# ---------------------------------------------------------------------------
# Password Hashing (Salted PBKDF2-HMAC-SHA256)
# ---------------------------------------------------------------------------

_PBKDF2_PREFIX = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 100_000
_MIN_PBKDF2_ITERATIONS = 100_000
_MAX_PBKDF2_ITERATIONS = 1_000_000


def hash_password(password: str) -> str:
    """
    Hash a plaintext password exactly as supplied (without stripping characters)
    using PBKDF2-HMAC-SHA256 with a random 16-byte salt.
    """
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ITERATIONS,
    )
    return f"{_PBKDF2_PREFIX}${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def needs_password_rehash(stored_hash: str) -> bool:
    """Returns True if the stored hash uses a legacy format and should be upgraded."""
    return not bool(stored_hash and stored_hash.startswith(f"{_PBKDF2_PREFIX}$"))


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """
    Verify plaintext password against stored PBKDF2 hash (with bounded iterations)
    or legacy unsalted SHA-256 hex digest when allowed. Preserves exact password characters.
    """
    if not plain_password or not stored_hash:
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
        if not (_MIN_PBKDF2_ITERATIONS <= iterations <= _MAX_PBKDF2_ITERATIONS):
            logger.warning("Rejected PBKDF2 hash with out-of-bounds iteration count.")
            return False
        if not salt or not expected_hex:
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            plain_password.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)

    if not allow_legacy_password_hashes():
        return False

    legacy_digest = hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy_digest, stored_hash)


# ---------------------------------------------------------------------------
# Signed Access Tokens (HS256 JWT format)
# ---------------------------------------------------------------------------


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _is_valid_timestamp(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(val)
    )


def create_access_token(
    user_id: str,
    email: str,
    name: str,
    expires_in_seconds: Optional[int] = None,
) -> str:
    """Create a signed HS256 JWT token for an authenticated citizen."""
    secret = _get_auth_secret()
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
        secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    sig_b64 = _b64url_encode(sig)
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def verify_access_token(token: str) -> Dict[str, Any]:
    """
    Validate an HS256 JWT signature, header, subject, and expiration strictly.
    Raises ValueError on malformed, tampered, non-finite, or expired tokens.
    """
    if not token or not isinstance(token, str):
        raise ValueError("Missing token.")

    parts = token.split(".")
    if len(parts) != 3 or any(not part for part in parts):
        raise ValueError("Invalid token structure.")

    header_b64, payload_b64, sig_b64 = parts
    try:
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        actual_sig = _b64url_decode(sig_b64)
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed token encoding.") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise ValueError("Invalid token JSON objects.")

    if header.get("alg") != "HS256":
        raise ValueError("Unsupported token algorithm.")
    if header.get("typ") not in (None, "JWT"):
        raise ValueError("Unsupported token type.")

    secret = _get_auth_secret()
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise ValueError("Invalid token signature.")

    exp = payload.get("exp")
    if not _is_valid_timestamp(exp):
        raise ValueError("Invalid token expiration claim.")
    if int(time.time()) > int(exp):
        raise ValueError("Token has expired.")

    if "iat" in payload and not _is_valid_timestamp(payload["iat"]):
        raise ValueError("Invalid token issued-at claim.")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise ValueError("Token subject missing.")

    return payload


def verify_api_key_constant_time(provided_key: Optional[str], expected_key: str) -> bool:
    """
    Compare API keys using constant-time digest comparison.
    Does not strip user-supplied keys so trailing/leading whitespace fails safely.
    """
    expected = expected_key.strip() if expected_key else ""
    if not expected or provided_key is None or provided_key == "":
        return False
    return hmac.compare_digest(provided_key, expected)


# ---------------------------------------------------------------------------
# FastAPI Authentication & Ownership Dependencies
# ---------------------------------------------------------------------------


def _parse_bearer_token(raw_authorization: str) -> str:
    """
    Strictly parse a raw Authorization header as 'Bearer <token>'.
    Rejects empty headers or non-Bearer schemes (e.g. Basic).
    """
    parts = raw_authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise ValueError("Authorization header must use 'Bearer <token>' format.")
    return parts[1].strip()


def _extract_raw_authorization(
    request: Request,
    fallback_header: Optional[str] = None,
) -> Optional[str]:
    """
    Read the raw Authorization header directly from the HTTP request so that an
    explicitly empty header (e.g. 'Authorization: ') stays distinguishable from
    an absent header (APIKeyHeader collapses '' to None).
    """
    if "authorization" in request.headers:
        return request.headers["authorization"]
    return fallback_header


def get_current_user(
    request: Request,
    raw_authorization: Optional[str] = Security(_auth_header_scheme),
) -> Dict[str, Any]:
    """Strict FastAPI dependency requiring a valid Bearer JWT access token."""
    header_value = _extract_raw_authorization(request, raw_authorization)
    if header_value is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Provide a valid Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        token = _parse_bearer_token(header_value)
        return verify_access_token(token)
    except RuntimeError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server authentication secret is not properly configured.",
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired authentication token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def get_optional_or_configured_user(
    request: Request,
    raw_authorization: Optional[str] = Security(_auth_header_scheme),
) -> Optional[Dict[str, Any]]:
    """
    Authentication dependency:
    - If ANY Authorization header is provided (including non-Bearer schemes or empty ''),
      strictly validates it as Bearer <JWT> and returns 401 on failure.
    - If omitted and strict auth / production mode is active, returns 401.
    - Otherwise returns None for development/test compatibility.
    """
    header_value = _extract_raw_authorization(request, raw_authorization)
    if header_value is not None:
        return get_current_user(request, header_value)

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
    - In strict/production mode, unowned legacy profiles are also protected (no anonymous
      or cross-user access).
    - Owned profiles strictly require current_user['sub'] == profile_owner_id.
    """
    if not profile_owner_id:
        if is_strict_auth_required():
            if current_user is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Authentication required to access citizen profiles.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: unowned legacy profile cannot be accessed in strict mode.",
            )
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


# ---------------------------------------------------------------------------
# Login Brute-Force Protection (MongoDB-backed when available, memory fallback)
# ---------------------------------------------------------------------------

_LOGIN_MAX_ATTEMPTS = int(os.getenv("AUTH_MAX_FAILED_ATTEMPTS", "5"))
_LOGIN_WINDOW_SECONDS = int(os.getenv("AUTH_LOCKOUT_SECONDS", "300"))
_login_attempts_lock = threading.Lock()
_memory_login_attempts: Dict[str, List[float]] = {}


def _attempt_key(email: str, client_ip: str) -> str:
    return f"{email.strip().lower()}|{client_ip.strip() or 'unknown'}"


def check_login_rate_limit(email: str, client_ip: str = "unknown") -> None:
    """Raise HTTP 429 if recent failed login attempts exceed the threshold."""
    now = time.time()
    cutoff = now - _LOGIN_WINDOW_SECONDS
    key = _attempt_key(email, client_ip)

    try:
        from database.mongodb import get_sync_db

        db = get_sync_db()
        if db is not None:
            coll = db["auth_login_attempts"]
            recent_count = coll.count_documents({"key": key, "ts": {"$gte": cutoff}})
            if recent_count >= _LOGIN_MAX_ATTEMPTS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed login attempts. Please try again later.",
                    headers={"Retry-After": str(_LOGIN_WINDOW_SECONDS)},
                )
            return
    except HTTPException:
        raise
    except Exception:
        pass

    with _login_attempts_lock:
        recent = [ts for ts in _memory_login_attempts.get(key, []) if ts >= cutoff]
        _memory_login_attempts[key] = recent
        if len(recent) >= _LOGIN_MAX_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Please try again later.",
                headers={"Retry-After": str(_LOGIN_WINDOW_SECONDS)},
            )


def record_failed_login(email: str, client_ip: str = "unknown") -> None:
    """Record a failed login timestamp for brute-force throttling."""
    now = time.time()
    key = _attempt_key(email, client_ip)

    try:
        from database.mongodb import get_sync_db

        db = get_sync_db()
        if db is not None:
            db["auth_login_attempts"].insert_one({"key": key, "ts": now})
            return
    except Exception:
        pass

    with _login_attempts_lock:
        _memory_login_attempts.setdefault(key, []).append(now)


def clear_login_attempts(email: Optional[str] = None, client_ip: Optional[str] = None) -> None:
    """Clear tracked failed login attempts (called on successful login or test reset)."""
    try:
        from database.mongodb import get_sync_db

        db = get_sync_db()
        if db is not None:
            if email is not None and client_ip is not None:
                db["auth_login_attempts"].delete_many({"key": _attempt_key(email, client_ip)})
            else:
                db["auth_login_attempts"].delete_many({})
    except Exception:
        pass

    with _login_attempts_lock:
        if email is not None and client_ip is not None:
            _memory_login_attempts.pop(_attempt_key(email, client_ip), None)
        else:
            _memory_login_attempts.clear()


# ---------------------------------------------------------------------------
# Shared CORS & Security Headers Configuration for All Entrypoints
# ---------------------------------------------------------------------------

_DEFAULT_DEV_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def resolve_cors_settings(default_origins: Optional[List[str]] = None) -> Tuple[List[str], bool]:
    """
    Resolve allowed CORS origins and credential policy safely.
    - Rejects wildcard '*' in production.
    - Disables allow_credentials whenever wildcard '*' is present in non-production.
    """
    env_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
    origins = (
        [o.strip() for o in env_origins.split(",") if o.strip()]
        if env_origins
        else list(default_origins or _DEFAULT_DEV_ORIGINS)
    )

    has_wildcard = "*" in origins
    if has_wildcard and is_production_env():
        raise RuntimeError(
            "Wildcard CORS origin '*' is not permitted in production."
        )

    allow_credentials = not has_wildcard
    return origins, allow_credentials


def configure_app_security(
    app: FastAPI,
    default_origins: Optional[List[str]] = None,
) -> None:
    """
    Attach consistent CORS policy and baseline HTTP security headers
    across all FastAPI application entrypoints.
    """
    if getattr(app.state, "security_configured", False):
        return

    if is_production_env():
        validate_production_security_config()

    origins, allow_credentials = resolve_cors_settings(default_origins=default_origins)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=allow_credentials,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith(("/api/auth", "/api/profile", "/api/v2/profile")):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.state.security_configured = True
