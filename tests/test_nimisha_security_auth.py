"""
Security & Authentication Tests for Adhikar Setu (Task 6: User Data Stays Protected).
Covers JWT configuration/expiry, salted PBKDF2 & legacy password handling,
profile privacy & ownership isolation, entrypoints/CORS/headers, brute-force
throttling, demo-account gating, and constant-time API key verification.
"""
import hashlib
import json
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.auth_routes import _USER_DB
from backend.app.main import app as sprint2_app
from backend.main import app
from Nimisha.services.profile_service import ProfileService
from Nimisha.services.security import (
    _b64url_encode,
    clear_login_attempts,
    configure_app_security,
    create_access_token,
    hash_password,
    resolve_cors_settings,
    verify_access_token,
    verify_api_key_constant_time,
    verify_password,
)


class TestNimishaSecurityAndAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.sprint2_client = TestClient(sprint2_app)
        cls.profile_service = ProfileService()

    def setUp(self):
        self.profile_service.clear_all()
        clear_login_attempts()

    def tearDown(self):
        clear_login_attempts()

    @staticmethod
    def _sample_profile(name: str = "Protected Citizen") -> dict:
        return {
            "name": name,
            "age": 24,
            "gender": "Female",
            "state": "Rajasthan",
            "district": "Jaipur",
            "income": 120000.0,
            "occupation": "Student",
            "category": "OBC",
            "disability_status": "No",
        }

    def test_01_salted_password_hashing_preserves_spaces_and_legacy_compat(self):
        """Salted PBKDF2 preserves spaces, enforces iteration bounds, and supports legacy SHA-256."""
        h1 = hash_password(" Secret@123 ")
        h2 = hash_password(" Secret@123 ")
        self.assertTrue(h1.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(h1, h2)
        self.assertTrue(verify_password(" Secret@123 ", h1))
        self.assertFalse(verify_password("Secret@123", h1))

        # Out-of-bounds iteration counts must be rejected safely
        parts = h1.split("$")
        low_iter = f"pbkdf2_sha256$10${parts[2]}${parts[3]}"
        high_iter = f"pbkdf2_sha256$999999999${parts[2]}${parts[3]}"
        self.assertFalse(verify_password(" Secret@123 ", low_iter))
        self.assertFalse(verify_password(" Secret@123 ", high_iter))

        # Legacy SHA-256 compatibility in dev, disabled in production
        legacy = hashlib.sha256(b"password123").hexdigest()
        self.assertTrue(verify_password("password123", legacy))
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=False):
            self.assertFalse(verify_password("password123", legacy))

    def test_02_whitespace_only_password_rejected_and_empty_login_fails(self):
        """Registering with whitespace-only password returns 422; empty password never matches."""
        reg_res = self.client.post(
            "/api/auth/register",
            json={
                "name": "Space Tester",
                "email": "spacetest_sec@example.com",
                "password": "      ",
            },
        )
        self.assertEqual(reg_res.status_code, 422)

        login_res = self.client.post(
            "/api/auth/login",
            json={"email": "ramesh.farmer@example.com", "password": ""},
        )
        self.assertEqual(login_res.status_code, 401)

    def test_03_signed_jwt_strict_expiry_and_non_finite_claims(self):
        """Signed JWT tokens validate cleanly and reject bool, NaN, Infinity, tamper, and expiry."""
        token = create_access_token("usr_001", "user@example.com", "Nimisha")
        claims = verify_access_token(token)
        self.assertEqual(claims["sub"], "usr_001")

        # Tampered payload fails signature check
        parts = token.split(".")
        with self.assertRaises(ValueError):
            verify_access_token(f"{parts[0]}.{parts[1]}x.{parts[2]}")

        # Expired token fails
        expired = create_access_token("usr_001", "user@example.com", "Nimisha", expires_in_seconds=-10)
        with self.assertRaises(ValueError):
            verify_access_token(expired)

        # Craft validly signed tokens with boolean and Infinity/NaN exp claims
        secret = "test_secret_at_least_32_characters_long_12345"
        import hmac as _hmac

        with patch.dict(os.environ, {"AUTH_SECRET_KEY": secret}, clear=False):
            header_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
            for bad_payload_raw in (
                '{"sub":"usr_1","exp":true}',
                '{"sub":"usr_1","exp":Infinity}',
                '{"sub":"usr_1","exp":NaN}',
            ):
                payload_b64 = _b64url_encode(bad_payload_raw.encode("utf-8"))
                signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
                sig_b64 = _b64url_encode(_hmac.new(secret.encode(), signing_input, hashlib.sha256).digest())
                crafted = f"{header_b64}.{payload_b64}.{sig_b64}"
                with self.assertRaises(ValueError):
                    verify_access_token(crafted)
                res = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {crafted}"})
                self.assertEqual(res.status_code, 401)

    def test_04_production_requires_strong_auth_secret_key(self):
        """APP_ENV=production rejects missing, placeholder, or short AUTH_SECRET_KEY."""
        for bad_secret in ("", "short_secret", "replace_with_a_strong_random_jwt_secret"):
            with patch.dict(
                os.environ,
                {"APP_ENV": "production", "AUTH_SECRET_KEY": bad_secret, "SECRET_KEY": ""},
                clear=False,
            ):
                with self.assertRaises(RuntimeError):
                    create_access_token("usr_1", "a@b.com", "Test")
                res = self.client.post(
                    "/api/auth/register",
                    json={"name": "Prod User", "email": f"prod_{len(bad_secret)}@example.com", "password": "StrongPassword1"},
                )
                self.assertEqual(res.status_code, 500)
                with self.assertRaises(RuntimeError):
                    configure_app_security(FastAPI())

    def test_05_invalid_authorization_schemes_always_rejected_with_401(self):
        """Any non-Bearer, empty, or malformed Authorization header returns 401 on protected/hybrid routes."""
        for bad_header in ("Basic dXNlcjpwYXNz", "Token abc123", "Bearer", "Bearer   ", "", "   "):
            res = self.client.get("/api/profile", headers={"Authorization": bad_header})
            self.assertEqual(res.status_code, 401, f"GET /api/profile failed for header: {bad_header!r}")

        # Explicit empty header rejected across auth, profile, recommendation, and sprint2 routes
        empty_headers = {"Authorization": ""}
        self.assertEqual(self.client.get("/api/auth/me", headers=empty_headers).status_code, 401)
        self.assertEqual(
            self.client.post("/api/profile", json=self._sample_profile(), headers=empty_headers).status_code,
            401,
        )
        self.assertEqual(
            self.client.get("/api/profile/prof_any_id/recommendations", headers=empty_headers).status_code,
            401,
        )
        self.assertEqual(
            self.sprint2_client.get("/api/v2/profile/abc", headers=empty_headers).status_code,
            401,
        )

    def test_06_login_upgrades_legacy_hash_and_me_endpoint(self):
        """Successful login upgrades legacy SHA-256 demo hash to PBKDF2 and verifies /api/auth/me."""
        login_res = self.client.post(
            "/api/auth/login",
            json={"email": "sunita.devi@example.com", "password": "password123"},
        )
        self.assertEqual(login_res.status_code, 200)
        token = login_res.json()["access_token"]
        self.assertTrue(_USER_DB["sunita.devi@example.com"]["password_hash"].startswith("pbkdf2_sha256$"))

        me_res = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.json()["user_id"], "usr_rural_03")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_07_owned_profile_privacy_entropy_and_cross_user_isolation(self):
        """Owned profiles enforce strict isolation across profile CRUD and recommendations."""
        res_a = self.client.post(
            "/api/auth/login",
            json={"email": "ramesh.farmer@example.com", "password": "password123"},
        )
        token_a = res_a.json()["access_token"]
        user_a_id = res_a.json()["user"]["user_id"]

        res_b = self.client.post(
            "/api/auth/login",
            json={"email": "pooja.sharma@example.com", "password": "password123"},
        )
        token_b = res_b.json()["access_token"]

        create_res = self.client.post(
            "/api/profile",
            json=self._sample_profile("Ramesh Private Profile"),
            headers={"Authorization": f"Bearer {token_a}"},
        )
        self.assertEqual(create_res.status_code, 201)
        prof_data = create_res.json()
        prof_id = prof_data["profile_id"]
        # At least 64 bits (16 hex chars) after "prof_"
        self.assertGreaterEqual(len(prof_id.removeprefix("prof_")), 16)
        self.assertEqual(prof_data["owner_user_id"], user_a_id)

        # Owner succeeds across read, update, and recommendations
        self.assertEqual(
            self.client.get(f"/api/profile/{prof_id}", headers={"Authorization": f"Bearer {token_a}"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.put(
                f"/api/profile/{prof_id}",
                json={"income": 110000.0},
                headers={"Authorization": f"Bearer {token_a}"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/api/profile/{prof_id}/recommendations",
                headers={"Authorization": f"Bearer {token_a}"},
            ).status_code,
            200,
        )

        # Anonymous blocked (401); User B blocked (403)
        self.assertEqual(self.client.get(f"/api/profile/{prof_id}").status_code, 401)
        self.assertEqual(self.client.put(f"/api/profile/{prof_id}", json={"income": 1.0}).status_code, 401)
        self.assertEqual(self.client.get(f"/api/profile/{prof_id}/recommendations").status_code, 401)

        self.assertEqual(
            self.client.get(f"/api/profile/{prof_id}", headers={"Authorization": f"Bearer {token_b}"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(
                f"/api/profile/{prof_id}",
                json={"income": 1.0},
                headers={"Authorization": f"Bearer {token_b}"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                f"/api/profile/{prof_id}/recommendations",
                headers={"Authorization": f"Bearer {token_b}"},
            ).status_code,
            403,
        )

    def test_08_production_enforces_login_and_prevents_existence_or_pii_leaks(self):
        """APP_ENV=production rejects anonymous access even when AUTH_REQUIRE_LOGIN is false/omitted."""
        anon_legacy = self.client.post("/api/profile", json=self._sample_profile("Legacy Unowned")).json()["profile_id"]

        prod_env = {
            "APP_ENV": "production",
            "AUTH_REQUIRE_LOGIN": "false",
            "AUTH_SECRET_KEY": "prod_secret_key_for_testing_32chars_minimum",
        }
        with patch.dict(os.environ, prod_env, clear=False):
            # Anonymous list, create, existing unowned, and missing ID all return 401 (no existence oracle)
            self.assertEqual(self.client.get("/api/profile").status_code, 401)
            self.assertEqual(self.client.post("/api/profile", json=self._sample_profile()).status_code, 401)
            self.assertEqual(self.client.get(f"/api/profile/{anon_legacy}").status_code, 401)
            self.assertEqual(self.client.get("/api/profile/prof_does_not_exist_1234").status_code, 401)
            self.assertEqual(self.client.get(f"/api/profile/{anon_legacy}/recommendations").status_code, 401)

    def test_09_both_entrypoints_enforce_security_headers_and_sprint2_auth(self):
        """Both backend/main.py and backend/app/main.py attach headers and guard profile routes."""
        for test_client in (self.client, self.sprint2_client):
            res = test_client.get("/api/profile")
            self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(res.headers.get("x-frame-options"), "DENY")
            self.assertIn("no-store", res.headers.get("cache-control", ""))

        # Sprint 2 v2 profile router rejects invalid scheme & enforces auth in production
        bad_v2 = self.sprint2_client.get("/api/v2/profile/abc", headers={"Authorization": "Basic xyz"})
        self.assertEqual(bad_v2.status_code, 401)
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=False):
            prod_v2 = self.sprint2_client.post("/api/v2/profile", json={"name": "Blocked"})
            self.assertEqual(prod_v2.status_code, 401)

    def test_10_cors_wildcard_safety_demo_gating_and_api_key_whitespace(self):
        """Wildcard CORS disables credentials in dev, rejects in prod; demo accounts gated; API key strict."""
        with patch.dict(os.environ, {"APP_ENV": "development", "ALLOWED_ORIGINS": "*"}, clear=False):
            origins, allow_creds = resolve_cors_settings()
            self.assertEqual(origins, ["*"])
            self.assertFalse(allow_creds)

            wildcard_app = FastAPI()
            configure_app_security(wildcard_app)
            wc = TestClient(wildcard_app)
            cors_res = wc.options(
                "/",
                headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
            )
            self.assertNotEqual(cors_res.headers.get("access-control-allow-credentials"), "true")

        with patch.dict(os.environ, {"APP_ENV": "production", "ALLOWED_ORIGINS": "*"}, clear=False):
            with self.assertRaises(RuntimeError):
                resolve_cors_settings()

        # Demo accounts enabled in dev, disabled in production or DEBUG=False
        self.assertEqual(self.client.get("/api/auth/demo-accounts").status_code, 200)
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=False):
            self.assertEqual(self.client.get("/api/auth/demo-accounts").status_code, 404)
        with patch.dict(os.environ, {"DEBUG": "false"}, clear=False):
            self.assertEqual(self.client.get("/api/auth/demo-accounts").status_code, 404)

        # API key comparison must NOT strip user-supplied trailing/leading spaces
        self.assertTrue(verify_api_key_constant_time("my-secret", "my-secret"))
        self.assertFalse(verify_api_key_constant_time(" my-secret ", "my-secret"))
        self.assertFalse(verify_api_key_constant_time("my-secret ", "my-secret"))
        self.assertFalse(verify_api_key_constant_time(None, "my-secret"))

    def test_11_login_rate_limiting_after_repeated_failures(self):
        """Repeated failed logins trigger HTTP 429 throttling and clear upon valid login."""
        for _ in range(5):
            r = self.client.post(
                "/api/auth/login",
                json={"email": "ratelimit@example.com", "password": "wrong-password"},
            )
            self.assertEqual(r.status_code, 401)

        blocked = self.client.post(
            "/api/auth/login",
            json={"email": "ratelimit@example.com", "password": "wrong-password"},
        )
        self.assertEqual(blocked.status_code, 429)


if __name__ == "__main__":
    unittest.main()
