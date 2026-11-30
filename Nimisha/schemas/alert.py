"""
Alert Schemas: Request and Response models for Firebase push notification endpoint.
"""
from pydantic import BaseModel, Field


class NotificationRequest(BaseModel):
    """
    Request payload for sending a Firebase Cloud Messaging push notification
    to a citizen's registered device.
    """

    fcm_token: str = Field(
        ...,
        min_length=1,
        description="Firebase Cloud Messaging (FCM) device registration token of the recipient.",
        examples=["dGhpcyBpcyBhIGZha2UgdG9rZW4..."],
    )
    title: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Notification title shown in the device notification tray.",
        examples=["New scheme available for you!"],
    )
    body: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Notification body / message text.",
        examples=["You may be eligible for PM Scholarship 2024. Tap to learn more."],
    )


class NotificationResponse(BaseModel):
    """
    Response after a push notification is dispatched via Firebase.
    """

    success: bool = Field(..., description="True if the notification was accepted by FCM.")
    message_id: str = Field(
        ...,
        description="FCM message identifier returned by Firebase (e.g. projects/xxx/messages/yyy).",
    )
