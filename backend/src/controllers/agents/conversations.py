"""
Agent API endpoints.

Provides REST API endpoints for managing and executing Google Agent SDK agents.
"""

import logging
import uuid

from beanie.operators import Or
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from src.controllers.agents.models import AgentResponse, CreateConversationRequest
from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.agent import Agent
from src.models_mongo.tenant import Account
from src.services.agents.agent_manager import AgentManager

logger = logging.getLogger(__name__)

# Create router
agents_conversations_router = APIRouter()

# Global agent manager instance
agent_manager = AgentManager()


# Conversation Management Endpoints


@agents_conversations_router.post("/conversations", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    request: CreateConversationRequest,
    current_account: Account = Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """
    Create a new conversation for an agent.

    Args:
        request: Conversation creation request
        current_account: Current authenticated user
        tenant_id: Tenant ID from JWT token

    Returns:
        Created conversation details
    """
    try:
        from src.services.billing import ChatBillingService
        from src.services.conversation_service import ConversationService

        # Convert agent_id to UUID
        try:
            agent_uuid = uuid.UUID(request.agent_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")

        # BILLING: Validate billing requirements for conversation creation
        billing_service = ChatBillingService()
        billing_result = await billing_service.validate_conversation_creation(tenant_id, current_account.id)
        if not billing_result.is_valid:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "error": billing_result.error.error_code.value,
                    "message": billing_result.error.message,
                    "error_code": billing_result.error.error_code.value,
                    **(billing_result.error.details or {}),
                },
            )

        # SECURITY: Single OR query to prevent timing attacks
        # Checks: (agent belongs to tenant) OR (agent is public)
        agent = await Agent.find_one(
            Agent.id == str(agent_uuid), Or(Agent.tenant_id == str(tenant_id), Agent.is_public == True)  # noqa: E712
        )
        if not agent:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent with ID '{request.agent_id}' not found"
            )

        valid_sources = {"web", "flutter", "widget", "whatsapp", "slack", "chrome"}
        source = request.source if request.source in valid_sources else "web"

        # Create conversation with current user's account_id
        conversation = await ConversationService.create_conversation(
            app_id=tenant_id,  # Using tenant ID as app_id
            agent_id=agent_uuid,
            session_id=request.session_id,
            name=request.name,
            account_id=current_account.id,  # Associate with current user
            source=source,
        )

        return AgentResponse(success=True, message="Conversation created successfully", data=conversation.to_dict())

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create conversation: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create conversation")


@agents_conversations_router.get("/{agent_id}/conversations", response_model=AgentResponse)
async def list_agent_conversations(
    agent_id: str,
    limit: int = 50,
    source: str | None = None,
    current_account: Account = Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """
    List all conversations for an agent.

    Args:
        agent_id: UUID of the agent
        limit: Maximum number of conversations to return
        source: Filter by channel source (web/flutter/widget/whatsapp/slack/chrome).
                The 'web' tab shows conversations with source='web' OR source IS NULL.
                Other tabs use exact match. Omit to return all conversations.
        current_account: Current authenticated user
        tenant_id: Tenant ID from JWT token

    Returns:
        List of conversations
    """
    try:
        # Convert agent_id to UUID
        try:
            agent_uuid = uuid.UUID(agent_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")

        # SECURITY: Single OR query to prevent timing attacks
        # Checks: (agent belongs to tenant) OR (agent is public)
        agent = await Agent.find_one(
            Agent.id == str(agent_uuid), Or(Agent.tenant_id == str(tenant_id), Agent.is_public == True)  # noqa: E712
        )
        if not agent:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent with ID '{agent_id}' not found")

        from src.models_mongo.conversation import Conversation

        # Build base filter depending on source
        valid_sources = {"web", "flutter", "widget", "whatsapp", "slack", "chrome"}
        if source and source in valid_sources and source != "web":
            # Non-web channels: conversations don't have account_id; filter by agent only
            base_filter = [
                Conversation.agent_id == str(agent_uuid),
                Conversation.source == source,
            ]
        elif source == "web" or source is None:
            if source == "web":
                # Web tab: source='web' OR source IS NULL (legacy rows)
                base_filter = [
                    Conversation.agent_id == str(agent_uuid),
                    Or(Conversation.source == "web", Conversation.source == None),  # noqa: E711
                    Conversation.account_id == str(current_account.id),
                ]
            else:
                # No source filter: show all conversations for this user
                base_filter = [
                    Conversation.agent_id == str(agent_uuid),
                    Conversation.account_id == str(current_account.id),
                ]
        else:
            # Unknown source value — return empty
            return AgentResponse(
                success=True,
                message="Found 0 conversations",
                data={"conversations": []},
            )

        conversations = (
            await Conversation.find(*base_filter).sort(-Conversation.updated_at).limit(limit).to_list()
        )

        conversations_list = [conv.to_dict() for conv in conversations]

        return AgentResponse(
            success=True,
            message=f"Found {len(conversations_list)} conversations",
            data={"conversations": conversations_list},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list conversations: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list conversations")


@agents_conversations_router.get("/conversations/{conversation_id}", response_model=AgentResponse)
async def get_conversation(
    conversation_id: str,
    include_messages: bool = False,
    current_account: Account = Depends(get_current_account),
):
    """
    Get a specific conversation.

    Args:
        conversation_id: UUID of the conversation
        include_messages: Whether to include messages
        current_account: Current authenticated user

    Returns:
        Conversation details
    """
    try:
        from src.models_mongo.conversation import Conversation
        from src.services.conversation_service import ConversationService

        # Convert conversation_id to UUID
        try:
            conversation_uuid = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid conversation ID format")

        # SECURITY: Get conversation and verify it belongs to current USER (account_id)
        conversation = await Conversation.find_one(
            Conversation.id == str(conversation_uuid),
            Conversation.account_id == str(current_account.id),  # SECURITY: Only allow access to user's own conversations
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Conversation with ID '{conversation_id}' not found"
            )

        messages = []
        if include_messages:
            messages = await ConversationService.get_conversation_messages(conversation_id=conversation_uuid)

        return AgentResponse(
            success=True,
            message="Conversation retrieved successfully",
            data=conversation.to_dict(include_messages=include_messages, messages=messages),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get conversation: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to get conversation")


class UpdateConversationRequest(BaseModel):
    """Request model for updating a conversation."""

    name: str | None = Field(None, description="New conversation name")
    summary: str | None = Field(None, description="Conversation summary")


@agents_conversations_router.put("/conversations/{conversation_id}", response_model=AgentResponse)
async def update_conversation(
    conversation_id: str,
    request: UpdateConversationRequest,
    current_account: Account = Depends(get_current_account),
):
    """
    Update a conversation.

    Args:
        conversation_id: UUID of the conversation
        request: Update request
        current_account: Current authenticated user

    Returns:
        Updated conversation details
    """
    try:
        from src.models_mongo.conversation import Conversation
        from src.services.conversation_service import ConversationService

        # Convert conversation_id to UUID
        try:
            conversation_uuid = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid conversation ID format")

        # SECURITY: Verify conversation belongs to current USER (account_id)
        conversation = await Conversation.find_one(
            Conversation.id == str(conversation_uuid),
            Conversation.account_id == str(current_account.id),
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Conversation with ID '{conversation_id}' not found"
            )

        # Update conversation
        conversation = await ConversationService.update_conversation(
            conversation_id=conversation_uuid, name=request.name, summary=request.summary
        )

        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Conversation with ID '{conversation_id}' not found"
            )

        return AgentResponse(success=True, message="Conversation updated successfully", data=conversation.to_dict())

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update conversation: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update conversation")


@agents_conversations_router.delete("/conversations/{conversation_id}", response_model=AgentResponse)
async def delete_conversation(
    conversation_id: str,
    current_account: Account = Depends(get_current_account),
):
    """
    Delete a conversation.

    Args:
        conversation_id: UUID of the conversation
        current_account: Current authenticated user

    Returns:
        Deletion confirmation
    """
    try:
        from src.models_mongo.conversation import Conversation
        from src.services.conversation_service import ConversationService

        # Convert conversation_id to UUID
        try:
            conversation_uuid = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid conversation ID format")

        # SECURITY: Verify conversation belongs to current USER (account_id)
        conversation = await Conversation.find_one(
            Conversation.id == str(conversation_uuid),
            Conversation.account_id == str(current_account.id),
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Conversation with ID '{conversation_id}' not found"
            )

        # Delete conversation
        deleted = await ConversationService.delete_conversation(conversation_id=conversation_uuid, soft_delete=True)

        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Conversation with ID '{conversation_id}' not found"
            )

        return AgentResponse(success=True, message="Conversation deleted successfully")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete conversation: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to delete conversation")


@agents_conversations_router.get("/conversations/{conversation_id}/messages", response_model=AgentResponse)
async def get_conversation_messages(
    conversation_id: str,
    limit: int | None = None,
    current_account: Account = Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """
    Get messages for a conversation.

    Args:
        conversation_id: UUID of the conversation
        limit: Maximum number of messages to return (capped at 500)
        current_account: Current authenticated user
        tenant_id: Tenant ID from JWT token

    Returns:
        List of messages
    """
    try:
        from src.models_mongo.conversation import Conversation
        from src.services.conversation_service import ConversationService

        # Convert conversation_id to UUID
        try:
            conversation_uuid = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid conversation ID format")

        # SECURITY: Allow if conversation belongs to this user (web conversations)
        conversation = await Conversation.find_one(
            Conversation.id == str(conversation_uuid),
            Conversation.account_id == str(current_account.id),
        )

        if not conversation:
            # Fallback for widget/flutter/slack/whatsapp conversations (no account_id):
            # Allowed if: tenant owner/admin OR the account that created the agent.
            from src.models_mongo.tenant import TenantAccountJoin

            join = await TenantAccountJoin.find_one(
                TenantAccountJoin.tenant_id == str(tenant_id),
                TenantAccountJoin.account_id == str(current_account.id),
            )
            is_admin = join and join.is_admin

            candidate_conversation = await Conversation.find_one(Conversation.id == str(conversation_uuid))
            if candidate_conversation and candidate_conversation.agent_id:
                owning_agent = await Agent.get(candidate_conversation.agent_id)
                if owning_agent and str(owning_agent.tenant_id) == str(tenant_id):
                    # Admins/owners see all conversations; others only see agents they created
                    if is_admin or str(owning_agent.created_by) == str(current_account.id):
                        conversation = candidate_conversation

        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Conversation with ID '{conversation_id}' not found"
            )

        # SECURITY: Clamp limit to prevent unbounded queries
        effective_limit = min(limit or 100, 500)

        # Get messages
        messages = await ConversationService.get_conversation_messages(
            conversation_id=conversation_uuid, limit=effective_limit
        )

        messages_list = [msg.to_dict() for msg in messages]

        return AgentResponse(
            success=True, message=f"Found {len(messages_list)} messages", data={"messages": messages_list}
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get conversation messages: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to get messages")


@agents_conversations_router.delete(
    "/conversations/{conversation_id}/messages/{message_id}", response_model=AgentResponse
)
async def delete_message(
    conversation_id: str,
    message_id: str,
    current_account: Account = Depends(get_current_account),
):
    """Delete a single message from a conversation."""
    try:
        from src.models_mongo.conversation import Conversation
        from src.models_mongo.message import Message

        try:
            conversation_uuid = uuid.UUID(conversation_id)
            message_uuid = uuid.UUID(message_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid ID format")

        # SECURITY: verify conversation belongs to current user
        conversation = await Conversation.find_one(
            Conversation.id == str(conversation_uuid),
            Conversation.account_id == str(current_account.id),
        )
        if not conversation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

        # Fetch and delete the message
        message = await Message.find_one(
            Message.id == str(message_uuid),
            Message.conversation_id == str(conversation_uuid),
        )
        if not message:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

        await message.delete()

        return AgentResponse(success=True, message="Message deleted successfully")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete message: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to delete message")
