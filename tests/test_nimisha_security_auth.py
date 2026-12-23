"""
Security & Authentication Tests for Adhikar Setu (Task 6: User Data Stays Protected).
"""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from Nimisha.services.profile_service import ProfileService
from Nimisha.services.security import (
    create_access_token,
    hash_password,
    verify_access_token,
    verify_api_key_constant_time,
    verify_password,
)


class TestNimishaSecurityAndAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.profile_service = ProfileService()

    def setUp(self):
        self.profile_service.clear_all()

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

    def test_01_salted_password_hashing_and_legacy_verify(self):
        """Salted PBKDF2 produces unique hashes and verifies both PBKDF2 and legacy hashes."""
        h1 = hash_password("Secret@123")
        h2 = hash_password("Secret@123")
        self.assertTrue(h1.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(h1, h2)
        self.assertTrue(verify_password("Secret@123", h1))
        self.assertFalse(verify_password("WrongPass", h1))

        # Legacy SHA-256 compatibility for pre-seeded demo users
        import hashlib
        legacy = hashlib.sha256(b"password123").hexdigest()
        self.assertTrue(verify_password("password123", legacy))
        self.assertFalse(verify_password("wrong", legacy))

    def test_02_signed_jwt_creation_verification_tamper_and_expiry(self):
        """Signed JWT tokens validate cleanly and reject tampering or expiration."""
        token = create_access_token("usr_001", "user@example.com", "Nimisha")
        claims = verify_access_token(token)
        self.assertEqual(claims["sub"], "usr_001")
        self.assertEqual(claims["email"], "user@example.com")

        # Tampered payload should fail signature check
        parts = token.split(".")
        tampered = f"{parts[0]}.{parts[1]}x.{parts[2]}"
        with self.assertRaises(ValueError):
            verify_access_token(tampered)

        # Expired token should fail
        expired = create_access_token("usr_001", "user@example.com", "Nimisha", expires_in_seconds=-10)
        with self.assertRaises(ValueError):
            verify_access_token(expired)

    def test_03_login_register_and_auth_me_endpoint(self):
        """Demo login and new registration issue real signed Bearer tokens validated by /api/auth/me."""
        login_res = self.client.post(
            "/api/auth/login",
            json={"email": "ramesh.farmer@example.com", "password": "password123"},
        )
        self.assertEqual(login_res.status_code, 200)
        token = login_res.json()["access_token"]
        self.assertEqual(len(token.split(".")), 3)

        me_res = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.json()["user_id"], "usr_farmer_01")

        # Missing or invalid token on /api/auth/me -> 401
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            self.client.get("/api/auth/me", headers={"Authorization": "Bearer bad.token.here"}).status_code,
            401,
        )

    def test_04_owned_profile_ownership_isolation_and_recommendations_guard(self):
        """Authenticated user profiles cannot be read, modified, or recommended to anonymous/other users."""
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

        # User A creates profile while authenticated
        create_res = self.client.post(
            "/api/profile",
            json=self._sample_profile("Ramesh Private Profile"),
            headers={"Authorization": f"Bearer {token_a}"},
        )
        self.assertEqual(create_res.status_code, 201)
        prof_data = create_res.json()
        prof_id = prof_data["profile_id"]
        self.assertEqual(prof_data["owner_user_id"], user_a_id)

        # Owner A can GET, PUT, and view recommendations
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

        # Anonymous caller is blocked (401)
        self.assertEqual(self.client.get(f"/api/profile/{prof_id}").status_code, 401)
        self.assertEqual(
            self.client.put(f"/api/profile/{prof_id}", json={"income": 1.0}).status_code,
            401,
        )
        self.assertEqual(self.client.get(f"/api/profile/{prof_id}/recommendations").status_code, 401)

        # User B (different authenticated user) receives 403 Forbidden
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

        # Listing profiles hides private owned profiles from anonymous callers & User B
        anon_list = self.client.get("/api/profile").json()
        self.assertFalse(any(p["profile_id"] == prof_id for p in anon_list))
        user_b_list = self.client.get("/api/profile", headers={"Authorization": f"Bearer {token_b}"}).json()
        self.assertEqual(user_b_list, [])
        user_a_list = self.client.get("/api/profile", headers={"Authorization": f"Bearer {token_a}"}).json()
        self.assertEqual([p["profile_id"] for p in user_a_list], [prof_id])

    def test_05_strict_auth_mode_blocks_anonymous_profile_calls(self):
        """When AUTH_REQUIRE_LOGIN=true, anonymous calls to profile routes are rejected with 401."""
        with patch.dict(os.environ, {"AUTH_REQUIRE_LOGIN": "true"}, clear=False):
            res = self.client.post("/api/profile", json=self._sample_profile())
            self.assertEqual(res.status_code, 401)
            self.assertEqual(self.client.get("/api/profile").status_code, 401)

    def test_06_malformed_bearer_token_always_rejected(self):
        """Supplying an invalid Bearer token is rejected with 401 even when strict mode is off."""
        res = self.client.get("/api/profile", headers={"Authorization": "Bearer invalid.jwt.token"})
        self.assertEqual(res.status_code, 401)

    def test_07_security_headers_and_constant_time_api_key(self):
        """Security headers are attached on sensitive endpoints and API key check is constant-time."""
        res = self.client.get("/api/profile")
        self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(res.headers.get("x-frame-options"), "DENY")
        self.assertIn("no-store", res.headers.get("cache-control", ""))

        self.assertTrue(verify_api_key_constant_time("my-secret", "my-secret"))
        self.assertFalse(verify_api_key_constant_time("wrong", "my-secret"))
        self.assertFalse(verify_api_key_constant_time(None, "my-secret"))
        self.assertFalse(verify_api_key_constant_time("any", ""))


if __name__ == "__main__":
    unittest.main()
