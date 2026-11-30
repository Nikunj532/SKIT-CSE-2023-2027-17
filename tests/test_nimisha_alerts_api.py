"""
Tests: Firebase push-notification service and API endpoint.

Strategy
--------
* firebase_admin is mocked at the sys.modules level so that tests run without
  a real Firebase project, credentials file, or network access.
* AlertService singleton state (_firebase_app, _init_error) is re-initialised
  per test by reloading the service module inside the patched env context.
* The FastAPI TestClient exercises the full HTTP layer including the
  X-API-Key authentication guard.

Coverage
--------
1. test_send_notification_success          – valid key + mocked SDK → 200, correct message_id
2. test_missing_api_key                    – no X-API-Key header → 401
3. test_wrong_api_key                      – wrong key → 401
4. test_firebase_sdk_error                 – SDK raises exception → 502
5. test_firebase_not_configured            – FIREBASE_CREDENTIALS_PATH unset → 503
6. test_alert_service_unit_send_success    – unit test: AlertService.send_push_notification()
7. test_alert_service_unit_not_configured  – unit test: RuntimeError when not configured
"""

import importlib
import os
import types
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


VALID_KEY = "test-secret-key-12345"
WRONG_KEY = "wrong-key"

VALID_PAYLOAD = {
    "fcm_token": "fake-fcm-token-abc123",
    "title": "New scheme available",
    "body": "You may be eligible for PM Scholarship 2024.",
}

FAKE_MESSAGE_ID = "projects/adhikar-setu/messages/msg-001"


# ---------------------------------------------------------------------------
# Helper: build a fresh TestClient with both env and sys.modules patched.
# ALL work (reload + app creation + HTTP call) must stay inside the with-block
# so that os.getenv() reads in the endpoint see the patched values.
# ---------------------------------------------------------------------------


def _firebase_mocks(creds_file=None, send_side_effect=FAKE_MESSAGE_ID):
    """Return (firebase_mock, messaging_mock, credentials_mock) tuple."""
    firebase_mock = types.ModuleType("firebase_admin")
    firebase_mock._apps = {"[DEFAULT]": MagicMock()}
    firebase_mock.get_app = MagicMock(return_value=MagicMock())
    firebase_mock.initialize_app = MagicMock(return_value=MagicMock())

    messaging_mock = types.ModuleType("firebase_admin.messaging")
    messaging_mock.Message = MagicMock()
    messaging_mock.Notification = MagicMock()
    if isinstance(send_side_effect, Exception) or (
        isinstance(send_side_effect, type) and issubclass(send_side_effect, Exception)
    ):
        messaging_mock.send = MagicMock(side_effect=send_side_effect)
    else:
        messaging_mock.send = MagicMock(return_value=send_side_effect)

    credentials_mock = types.ModuleType("firebase_admin.credentials")
    credentials_mock.Certificate = MagicMock()

    return firebase_mock, messaging_mock, credentials_mock


# ---------------------------------------------------------------------------
# 1. Success path
# ---------------------------------------------------------------------------


def test_send_notification_success(tmp_path):
    """POST /citizen/notify with valid key and mocked SDK returns 200 + message_id."""
    creds_file = tmp_path / "serviceAccountKey.json"
    creds_file.write_text("{}")

    fb, msg, creds = _firebase_mocks(send_side_effect=FAKE_MESSAGE_ID)

    env = {
        "FIREBASE_CREDENTIALS_PATH": str(creds_file),
        "ALERT_API_KEY": VALID_KEY,
    }
    modules = {
        "firebase_admin": fb,
        "firebase_admin.messaging": msg,
        "firebase_admin.credentials": creds,
    }

    with patch.dict(os.environ, env, clear=False), patch.dict("sys.modules", modules):
        import Nimisha.services.alert_service as svc_mod
        import Nimisha.api.alert_routes as routes_mod

        importlib.reload(svc_mod)
        importlib.reload(routes_mod)

        app = FastAPI()
        app.include_router(routes_mod.router)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post(
            "/citizen/notify",
            json=VALID_PAYLOAD,
            headers={"X-API-Key": VALID_KEY},
        )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["success"] is True
    assert data["message_id"] == FAKE_MESSAGE_ID


# ---------------------------------------------------------------------------
# 2. Missing API key → 401
# ---------------------------------------------------------------------------


def test_missing_api_key(tmp_path):
    """POST /citizen/notify without X-API-Key header returns 401."""
    creds_file = tmp_path / "serviceAccountKey.json"
    creds_file.write_text("{}")

    fb, _, creds = _firebase_mocks()

    env = {
        "FIREBASE_CREDENTIALS_PATH": str(creds_file),
        "ALERT_API_KEY": VALID_KEY,
    }
    modules = {
        "firebase_admin": fb,
        "firebase_admin.credentials": creds,
    }

    with patch.dict(os.environ, env, clear=False), patch.dict("sys.modules", modules):
        import Nimisha.services.alert_service as svc_mod
        import Nimisha.api.alert_routes as routes_mod

        importlib.reload(svc_mod)
        importlib.reload(routes_mod)

        app = FastAPI()
        app.include_router(routes_mod.router)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post("/citizen/notify", json=VALID_PAYLOAD)  # no header

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# 3. Wrong API key → 401
# ---------------------------------------------------------------------------


def test_wrong_api_key(tmp_path):
    """POST /citizen/notify with incorrect X-API-Key returns 401."""
    creds_file = tmp_path / "serviceAccountKey.json"
    creds_file.write_text("{}")

    fb, _, creds = _firebase_mocks()

    env = {
        "FIREBASE_CREDENTIALS_PATH": str(creds_file),
        "ALERT_API_KEY": VALID_KEY,
    }
    modules = {
        "firebase_admin": fb,
        "firebase_admin.credentials": creds,
    }

    with patch.dict(os.environ, env, clear=False), patch.dict("sys.modules", modules):
        import Nimisha.services.alert_service as svc_mod
        import Nimisha.api.alert_routes as routes_mod

        importlib.reload(svc_mod)
        importlib.reload(routes_mod)

        app = FastAPI()
        app.include_router(routes_mod.router)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post(
            "/citizen/notify",
            json=VALID_PAYLOAD,
            headers={"X-API-Key": WRONG_KEY},
        )

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# 4. Firebase SDK raises an exception → 502
# ---------------------------------------------------------------------------


def test_firebase_sdk_error(tmp_path):
    """POST /citizen/notify when FCM send raises an exception returns 502."""
    creds_file = tmp_path / "serviceAccountKey.json"
    creds_file.write_text("{}")

    fb, msg, creds = _firebase_mocks(send_side_effect=Exception("FCM quota exceeded"))

    env = {
        "FIREBASE_CREDENTIALS_PATH": str(creds_file),
        "ALERT_API_KEY": VALID_KEY,
    }
    modules = {
        "firebase_admin": fb,
        "firebase_admin.messaging": msg,
        "firebase_admin.credentials": creds,
    }

    with patch.dict(os.environ, env, clear=False), patch.dict("sys.modules", modules):
        import Nimisha.services.alert_service as svc_mod
        import Nimisha.api.alert_routes as routes_mod

        importlib.reload(svc_mod)
        importlib.reload(routes_mod)

        app = FastAPI()
        app.include_router(routes_mod.router)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post(
            "/citizen/notify",
            json=VALID_PAYLOAD,
            headers={"X-API-Key": VALID_KEY},
        )

    assert response.status_code == 502
    assert "FCM quota exceeded" in response.json()["detail"]


# ---------------------------------------------------------------------------
# 5. FIREBASE_CREDENTIALS_PATH not set → 503
# ---------------------------------------------------------------------------


def test_firebase_not_configured():
    """POST /citizen/notify when FIREBASE_CREDENTIALS_PATH is unset returns 503."""
    env = {
        "FIREBASE_CREDENTIALS_PATH": "",   # explicitly empty → SDK skips init
        "ALERT_API_KEY": VALID_KEY,
    }

    with patch.dict(os.environ, env, clear=False), patch.dict(
        "sys.modules", {"firebase_admin": None}
    ):
        import Nimisha.services.alert_service as svc_mod
        import Nimisha.api.alert_routes as routes_mod

        importlib.reload(svc_mod)
        importlib.reload(routes_mod)

        app = FastAPI()
        app.include_router(routes_mod.router)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post(
            "/citizen/notify",
            json=VALID_PAYLOAD,
            headers={"X-API-Key": VALID_KEY},
        )

    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"].lower()


# ---------------------------------------------------------------------------
# 6. Unit: AlertService.send_push_notification() happy path
# ---------------------------------------------------------------------------


def test_alert_service_unit_send_success(tmp_path):
    """AlertService.send_push_notification returns the FCM message_id string."""
    creds_file = tmp_path / "serviceAccountKey.json"
    creds_file.write_text("{}")

    fb, msg, creds = _firebase_mocks(send_side_effect=FAKE_MESSAGE_ID)

    env = {"FIREBASE_CREDENTIALS_PATH": str(creds_file)}
    modules = {
        "firebase_admin": fb,
        "firebase_admin.messaging": msg,
        "firebase_admin.credentials": creds,
    }

    with patch.dict(os.environ, env, clear=False), patch.dict("sys.modules", modules):
        import Nimisha.services.alert_service as svc_mod

        importlib.reload(svc_mod)

        result = svc_mod.AlertService.send_push_notification(
            fcm_token="test-token",
            title="Hello",
            body="World",
        )

    assert result == FAKE_MESSAGE_ID
    msg.send.assert_called_once()


# ---------------------------------------------------------------------------
# 7. Unit: AlertService raises RuntimeError when not configured
# ---------------------------------------------------------------------------


def test_alert_service_unit_not_configured():
    """AlertService.send_push_notification raises RuntimeError if SDK not init'd."""
    with patch.dict(os.environ, {"FIREBASE_CREDENTIALS_PATH": ""}, clear=False):
        import Nimisha.services.alert_service as svc_mod

        importlib.reload(svc_mod)

        assert not svc_mod.AlertService.is_configured()
        assert svc_mod.AlertService.configuration_error() is not None

        with pytest.raises(RuntimeError):
            svc_mod.AlertService.send_push_notification(
                fcm_token="t", title="t", body="b"
            )
