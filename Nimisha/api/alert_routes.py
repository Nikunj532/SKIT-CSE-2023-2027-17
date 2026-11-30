"""
Alert Routes: FastAPI endpoint for sending Firebase push notifications.

Endpoint:
    POST /citizen/notify

Authentication:
    Requires a valid X-API-Key header matching the ALERT_API_KEY environment
    variable.  Returns HTTP 401 if the key is absent or incorrect.
    Returns HTTP 503 if Firebase credentials are not configured.
    Returns HTTP 502 on any Firebase SDK / FCM transmission error.
"""
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader

from Nimisha.schemas.alert import NotificationRequest, NotificationResponse
from Nimisha.services.alert_service import AlertService

logger = logging.getLogger("adhikar_setu.alert_routes")

router = APIRouter(prefix="/citizen", tags=["Citizen Alerts"])

# ---------------------------------------------------------------------------
# API-key authentication dependency
# ---------------------------------------------------------------------------
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _require_api_key(api_key: str = Security(_api_key_header)) -> str:
    """
    FastAPI dependency that enforces X-API-Key authentication.

    The expected key is read from the ALERT_API_KEY environment variable.
    If the variable is unset the endpoint is effectively locked (no key will
    ever match) until it is configured — a safe default.
    """
    expected_key = os.getenv("ALERT_API_KEY", "").strip()

    # Treat an empty / missing expected key the same as a wrong key so that
    # a misconfigured server never accidentally accepts unauthenticated calls.
    if not expected_key or api_key != expected_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key. Provide a valid X-API-Key header.",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return api_key


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.post(
    "/notify",
    response_model=NotificationResponse,
    status_code=status.HTTP_200_OK,
    summary="Send a push notification to a citizen's device",
    description=(
        "Dispatches a Firebase Cloud Messaging push notification to the device "
        "identified by the supplied FCM token. "
        "Requires a valid **X-API-Key** header.\n\n"
        "- Returns **200** with the FCM message ID on success.\n"
        "- Returns **401** if the API key is missing or incorrect.\n"
        "- Returns **503** if Firebase credentials are not configured on the server.\n"
        "- Returns **502** if Firebase / FCM rejects the message."
    ),
)
def send_notification(
    payload: NotificationRequest,
    _api_key: str = Depends(_require_api_key),
) -> NotificationResponse:
    """Send a Firebase push notification to a citizen device."""

    # Guard: Firebase not configured
    if not AlertService.is_configured():
        config_err = AlertService.configuration_error() or "Firebase SDK not initialised."
        logger.error("Notification request rejected — Firebase not configured: %s", config_err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Push notification service is unavailable: {config_err}",
        )

    try:
        message_id = AlertService.send_push_notification(
            fcm_token=payload.fcm_token,
            title=payload.title,
            body=payload.body,
        )
    except RuntimeError as exc:
        # SDK not initialised (should be caught by is_configured above, but belt-and-braces)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("FCM send failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Firebase Cloud Messaging error: {exc}",
        ) from exc

    return NotificationResponse(success=True, message_id=message_id)
