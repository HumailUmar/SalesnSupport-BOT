"""
Billing Celery Background Tasks

Handles async credit deduction for chat messages and agent executions.
"""

import asyncio
import json
import logging
import uuid

from celery import shared_task

from src.models_mongo.credit_transaction import ActionType, TransactionType
from src.services.billing.credit_service import CreditService

logger = logging.getLogger(__name__)


@shared_task(name="billing.deduct_credits", bind=True, max_retries=3)
def deduct_credits_async(
    self,
    tenant_id: str,
    user_id: str | None,
    agent_id: str,
    action_type: str,
    metadata: dict | None = None,
):
    """
    Async task to deduct credits for chat or agent execution.

    Args:
        tenant_id: Tenant UUID string
        user_id: User UUID string (optional)
        agent_id: Agent UUID string
        action_type: Action type name (from ActionType enum)
        metadata: Additional metadata (conversation_id, message_id, etc.)

    Returns:
        dict: Result with transaction_id and status
    """

    async def _deduct():
        try:
            # Convert string UUIDs to UUID objects
            tenant_uuid = uuid.UUID(tenant_id)
            agent_uuid = uuid.UUID(agent_id)

            # Convert action_type string to ActionType enum
            try:
                action = ActionType[action_type]
            except KeyError:
                logger.error(f"Invalid action type: {action_type}")
                # Default to CHAT_MESSAGE if invalid
                action = ActionType.CHAT_MESSAGE

            # Calculate credit cost
            credit_cost = ActionType.get_credit_cost(action)

            # Build description
            description = f"Credit deduction for {action_type}"
            if metadata:
                agent_name = metadata.get("agent_name", "Unknown Agent")
                model = metadata.get("model", "Unknown Model")
                description = f"Chat message via {agent_name} using {model}"

            # Build reference info
            reference_id = None
            reference_type = None
            if metadata and "conversation_id" in metadata:
                reference_id = uuid.UUID(metadata["conversation_id"])
                reference_type = "conversation"

            # Deduct credits
            credit_service = CreditService()
            transaction = await credit_service.deduct_credits(
                tenant_id=tenant_uuid,
                amount=credit_cost,
                transaction_type=TransactionType.USAGE,
                description=description,
                reference_id=reference_id,
                reference_type=reference_type,
            )

            logger.info(
                f"Deducted {credit_cost} credits for tenant {tenant_id}, "
                f"action {action_type}, transaction {transaction.id}"
            )

            return {
                "status": "success",
                "transaction_id": str(transaction.id),
                "credits_deducted": credit_cost,
                "balance_after": transaction.balance_after,
            }

        except ValueError as e:
            # Insufficient credits - log but don't retry
            logger.warning(f"Insufficient credits for tenant {tenant_id}: {e}")
            return {
                "status": "insufficient_credits",
                "error": str(e),
            }

        except Exception as e:
            logger.error(f"Error deducting credits for tenant {tenant_id}: {e}", exc_info=True)
            # Retry on unexpected errors
            raise self.retry(exc=e, countdown=60)  # Retry after 60 seconds

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_deduct())
