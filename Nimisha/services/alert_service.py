"""
Alert Service: Firebase Admin SDK initialisation and push-notification dispatch.

Configuration (via environment variables — never hard-coded):
    FIREBASE_CREDENTIALS_PATH  Path to the Firebase service account JSON key file.
                               If unset the SDK is not initialised and the endpoint
                               returns 503 until the variable is supplied.

The SDK app is initialised exactly once (singleton) at module import time so that
repeated endpoint calls do not re-initialise credentials.
"""
import logging
import os
from typing import Optional

try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv(override=False)
except ImportError:
    pass

logger = logging.getLogger("adhikar_setu.alert_service")

# ---------------------------------------------------------------------------
# SDK singleton initialisation
# ---------------------------------------------------------------------------
_firebase_app = None          # holds firebase_admin.App once initialised
_init_error: Optional[str] = None  # human-readable reason if init failed


def _initialise_firebase() -> None:
    """
    Attempt to initialise the Firebase Admin SDK using the service account
    JSON file at FIREBASE_CREDENTIALS_PATH.  Called once at import time.
    Safe to call if already initialised (no-op).
    """
    global _firebase_app, _init_error

    credentials_path = os.getenv("FIREBASE_CREDENTIALS_PATH", "").strip()

    if not credentials_path:
        _init_error = (
            "FIREBASE_CREDENTIALS_PATH environment variable is not set. "
            "Push notifications are unavailable until it is configured."
        )
        logger.warning(_init_error)
        return

    if not os.path.isfile(credentials_path):
        _init_error = (
            f"Firebase credentials file not found at '{credentials_path}'. "
            "Push notifications are unavailable."
        )
        logger.error(_init_error)
        return

    try:
        import firebase_admin  # noqa: PLC0415
        from firebase_admin import credentials  # noqa: PLC0415

        # Guard: do not re-initialise if an app already exists
        if not firebase_admin._apps:  # pylint: disable=protected-access
            cred = credentials.Certificate(credentials_path)
            _firebase_app = firebase_admin.initialize_app(cred)
            logger.info(
                "Firebase Admin SDK initialised successfully from '%s'.",
                credentials_path,
            )
        else:
            _firebase_app = firebase_admin.get_app()
            logger.debug("Firebase Admin SDK already initialised; reusing existing app.")

        _init_error = None  # clear any previous error

    except Exception as exc:  # pragma: no cover
        _init_error = f"Firebase Admin SDK initialisation failed: {exc}"
        logger.exception(_init_error)


# Run once at import time
_initialise_firebase()


# ---------------------------------------------------------------------------
# Public service class
# ---------------------------------------------------------------------------


class AlertService:
    """
    Thin wrapper around Firebase Admin Messaging for sending FCM push notifications.
    Keeps business logic separate from the HTTP layer.
    """

    @staticmethod
    def is_configured() -> bool:
        """Return True if the Firebase SDK was initialised successfully."""
        return _firebase_app is not None and _init_error is None

    @staticmethod
    def configuration_error() -> Optional[str]:
        """Return the human-readable error string if SDK init failed, else None."""
        return _init_error

    @staticmethod
    def send_push_notification(fcm_token: str, title: str, body: str) -> str:
        """
        Send a Firebase Cloud Messaging push notification to a single device.

        Args:
            fcm_token: FCM registration token of the target device.
            title:     Notification title.
            body:      Notification body text.

        Returns:
            The FCM message ID string (e.g. ``projects/my-proj/messages/abc123``).

        Raises:
            RuntimeError:  If the Firebase SDK is not configured.
            Exception:     Propagates any FCM / network error from the SDK.
        """
        if not AlertService.is_configured():
            raise RuntimeError(
                _init_error or "Firebase Admin SDK is not initialised."
            )

        from firebase_admin import messaging  # noqa: PLC0415

        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            token=fcm_token,
        )

        message_id: str = messaging.send(message)
        logger.info("FCM notification sent — message_id=%s", message_id)
        return message_id
