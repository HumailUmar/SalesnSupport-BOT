"""
Notification Celery Background Tasks

Handles async notifications for scheduled tasks and FCM push notifications.
"""

import asyncio
import logging
import uuid

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="notifications.send_task_notification", bind=True, max_retries=3)
def send_task_notification(self, execution_id: str):
    """
    Send notification for a scheduled task execution.

    Args:
        execution_id: Task execution UUID string

    Returns:
        dict: Result with status
    """

    async def _send():
        try:
            # TODO: Implement actual notification sending
            # For now, just log the notification
            logger.info(f"Sending notification for task execution: {execution_id}")

            # Placeholder for notification logic:
            # 1. Fetch the execution record
            # 2. Get task details and notification settings
            # 3. Send email/slack/webhook notification
            # 4. Update notification status

            return {
                "status": "success",
                "execution_id": execution_id,
                "message": "Notification sent successfully",
            }

        except Exception as e:
            logger.error(f"Error sending task notification for {execution_id}: {e}", exc_info=True)
            # Retry on unexpected errors
            raise self.retry(exc=e, countdown=60)

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_send())


@shared_task(name="notifications.send_fcm_push", bind=True, max_retries=3)
def send_fcm_push_task(
    self,
    widget_id: str,
    conversation_id: str,
    agent_name: str,
    reply_preview: str,
):
    """
    Send FCM push notification for a widget conversation.

    Args:
        widget_id: Widget UUID string
        conversation_id: Conversation UUID string
        agent_name: Agent name
        reply_preview: Preview of the reply message

    Returns:
        dict: Result with status
    """

    async def _send():
        try:
            # TODO: Implement actual FCM push notification
            # For now, just log the notification
            logger.info(
                f"Sending FCM push notification: widget={widget_id}, "
                f"conversation={conversation_id}, agent={agent_name}, "
                f"preview={reply_preview[:50]}..."
            )

            # Placeholder for FCM logic:
            # 1. Get widget settings and FCM tokens
            # 2. Build FCM notification payload
            # 3. Send via Firebase Admin SDK
            # 4. Track delivery status

            return {
                "status": "success",
                "widget_id": widget_id,
                "conversation_id": conversation_id,
                "message": "FCM notification sent successfully",
            }

        except Exception as e:
            logger.error(
                f"Error sending FCM push for widget {widget_id}: {e}",
                exc_info=True,
            )
            # Retry on unexpected errors
            raise self.retry(exc=e, countdown=60)

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_send())
