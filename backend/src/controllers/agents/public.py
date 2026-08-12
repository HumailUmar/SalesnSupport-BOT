"""
Agent API endpoints.

Provides REST API endpoints for managing and executing Google Agent SDK agents.
"""

import logging
import re
import uuid

from beanie.operators import In, Or, RegEx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from src.controllers.agents.models import AgentResponse
from src.models_mongo.agent import Agent
from src.models_mongo.agent_pricing import AgentPricing
from src.models_mongo.agent_public_profile import AgentPublicProfile
from src.services.agents.agent_manager import AgentManager
from src.services.storage.s3_storage import S3StorageService

logger = logging.getLogger(__name__)

# Create router
agents_public_router = APIRouter()

# Global agent manager instance
agent_manager = AgentManager()


def get_avatar_url(avatar: str | None) -> str | None:
    """
    Convert S3 avatar path to presigned URL.

    Args:
        avatar: S3 key or URL

    Returns:
        Presigned URL or None if no avatar
    """
    if not avatar:
        return None

    # If it's already an HTTP URL, return as-is
    if avatar.startswith(("http://", "https://")):
        return avatar

    # If it's an S3 key or s3:// URI, generate presigned URL
    if avatar.startswith("s3://") or "/" in avatar:
        try:
            s3_service = S3StorageService()
            # Generate presigned URL valid for 7 days
            return s3_service.generate_presigned_url(avatar, expiration=86400 * 7)
        except Exception as e:
            logger.error(f"Failed to generate presigned URL for avatar: {e}")
            return None

    return avatar


# Public Agents Endpoints


@agents_public_router.get("/public", response_model=AgentResponse)
async def list_public_agents(
    category: str | None = None,
    search: str | None = None,
    sort_by: str = "popular",
    limit: int = 50,
    offset: int = 0,
):
    """
    List all public agents available in the marketplace.

    Args:
        category: Filter by category
        search: Search query for name/description
        sort_by: Sort order (popular, recent, name, rating)
        limit: Maximum number of agents to return
        offset: Offset for pagination

    Returns:
        List of public agents with stats
    """
    try:
        # Base filters for public agents
        conditions = [Agent.is_public == True]  # noqa: E712

        if category:
            conditions.append(Agent.category == category)

        if search:
            escaped_search = re.escape(search)
            conditions.append(
                Or(
                    RegEx(Agent.agent_name, escaped_search, "i"),
                    RegEx(Agent.description, escaped_search, "i"),
                )
            )

        # Get total count before pagination
        total_count = await Agent.find(*conditions).count()

        # Apply sorting + pagination
        if sort_by == "rating":
            # No direct computed-field sort in Beanie's find(); use an aggregation
            # pipeline (chained off find(), which prepends its own filter) so the
            # likes-minus-dislikes ranking still happens DB-side.
            pipeline = [
                {"$addFields": {"_rating_score": {"$subtract": ["$likes_count", "$dislikes_count"]}}},
                {"$sort": {"_rating_score": -1}},
                {"$skip": offset},
                {"$limit": limit},
            ]
            agents = await Agent.find(*conditions).aggregate(pipeline, projection_model=Agent).to_list()
        else:
            query = Agent.find(*conditions)
            if sort_by == "popular":
                query = query.sort(-Agent.usage_count)
            elif sort_by == "recent":
                query = query.sort(-Agent.created_at)
            elif sort_by == "name":
                query = query.sort(+Agent.agent_name)
            agents = await query.skip(offset).limit(limit).to_list()

        # Fetch published slugs for all agents in one query
        agent_ids = [a.id for a in agents]
        slug_map: dict[str, str] = {}
        pricing_map: dict[str, AgentPricing] = {}
        if agent_ids:
            profile_docs = await AgentPublicProfile.find(
                In(AgentPublicProfile.agent_id, agent_ids), AgentPublicProfile.is_published == True  # noqa: E712
            ).to_list()
            slug_map = {doc.agent_id: doc.slug for doc in profile_docs}

            pricing_docs = await AgentPricing.find(
                In(AgentPricing.agent_id, agent_ids), AgentPricing.is_active == True  # noqa: E712
            ).to_list()
            pricing_map = {p.agent_id: p for p in pricing_docs}

        # Build response
        agents_list = []
        for agent in agents:
            pricing = pricing_map.get(agent.id)
            pricing_data = None
            if pricing:
                pricing_data = {
                    "model": pricing.pricing_model,
                    "is_free": pricing.pricing_model == "FREE",
                    "credits_per_use": pricing.credits_per_use,
                    "session_credits": pricing.session_credits,
                    "daily_credits": pricing.daily_credits,
                    "weekly_credits": pricing.weekly_credits,
                    "monthly_credits": pricing.monthly_subscription_credits,
                    "trial_messages": pricing.trial_messages or 0,
                }
            agents_list.append(
                {
                    "id": str(agent.id),
                    "agent_name": agent.agent_name,
                    "slug": slug_map.get(agent.id),
                    "description": agent.description,
                    "avatar": get_avatar_url(agent.avatar),
                    "category": agent.category,
                    "tags": agent.tags or [],
                    "likes_count": agent.likes_count,
                    "dislikes_count": agent.dislikes_count,
                    "usage_count": agent.usage_count,
                    "model_name": agent.llm_config.get("model", "Unknown Model"),
                    "provider": agent.llm_config.get("provider", "Unknown"),
                    "created_at": agent.created_at.isoformat(),
                    "pricing": pricing_data,
                }
            )

        return AgentResponse(
            success=True,
            message=f"Found {len(agents_list)} public agents",
            data={"agents": agents_list, "total": total_count, "limit": limit, "offset": offset},
        )

    except Exception as e:
        logger.error(f"Failed to list public agents: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list public agents")


@agents_public_router.get("/public/{agent_id}", response_model=AgentResponse)
async def get_public_agent_details(agent_id: str, user_id: str | None = None):
    """
    Get detailed information about a public agent.

    Args:
        agent_id: UUID of the agent
        user_id: Optional user ID to check if user has rated

    Returns:
        Agent details with tools, capabilities, and user rating
    """
    try:
        from src.models_mongo.agent_rating import AgentRating
        from src.models_mongo.agent_tool import AgentTool

        # Convert string to UUID
        try:
            agent_uuid = uuid.UUID(agent_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")

        # Get agent
        agent = await Agent.find_one(Agent.id == str(agent_uuid), Agent.is_public == True)  # noqa: E712

        if not agent:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Public agent with ID '{agent_id}' not found"
            )

        # Get agent tools
        agent_tools = await AgentTool.find(
            AgentTool.agent_id == str(agent_uuid), AgentTool.enabled == True  # noqa: E712
        ).to_list()

        tools_list = [
            {"name": tool.tool_name, "description": tool.config.get("description", "")} for tool in agent_tools
        ]

        # Get user's rating if user_id provided
        user_rating = None
        if user_id:
            rating = await AgentRating.find_one(
                AgentRating.agent_id == str(agent_uuid), AgentRating.user_id == user_id
            )
            if rating:
                user_rating = rating.rating

        # Increment usage count
        agent.usage_count += 1
        await agent.save()

        return AgentResponse(
            success=True,
            message="Agent details retrieved",
            data={
                "id": str(agent.id),
                "agent_name": agent.agent_name,
                "description": agent.description,
                "avatar": get_avatar_url(agent.avatar),
                "system_prompt": agent.system_prompt,
                "category": agent.category,
                "tags": agent.tags or [],
                "likes_count": agent.likes_count,
                "dislikes_count": agent.dislikes_count,
                "usage_count": agent.usage_count,
                "model_name": agent.llm_config.get("model", "Unknown Model"),
                "provider": agent.llm_config.get("provider", "Unknown"),
                "tools": tools_list,
                "user_rating": user_rating,
                "allow_subscriptions": agent.allow_subscriptions,
                "created_at": agent.created_at.isoformat(),
            },
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get public agent details: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to get agent details")


class RateAgentRequest(BaseModel):
    """Request model for rating an agent."""

    rating: str = Field(..., description="Rating: 'like' or 'dislike'")
    user_id: str = Field(..., description="User identifier (email, session ID, or UUID)")


@agents_public_router.post("/public/{agent_id}/rate", response_model=AgentResponse)
async def rate_agent(agent_id: str, request: RateAgentRequest):
    """
    Rate a public agent (like or dislike).

    Args:
        agent_id: UUID of the agent
        request: Rating request

    Returns:
        Updated rating counts
    """
    try:
        from src.models_mongo.agent_rating import AgentRating

        # Validate rating value
        if request.rating not in ["like", "dislike"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rating must be 'like' or 'dislike'")

        # Convert string to UUID
        try:
            agent_uuid = uuid.UUID(agent_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")

        # Get agent
        agent = await Agent.find_one(Agent.id == str(agent_uuid), Agent.is_public == True)  # noqa: E712

        if not agent:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Public agent with ID '{agent_id}' not found"
            )

        # Check if user has already rated
        existing_rating = await AgentRating.find_one(
            AgentRating.agent_id == str(agent_uuid), AgentRating.user_id == request.user_id
        )

        if existing_rating:
            # Update existing rating
            old_rating = existing_rating.rating

            # Decrement old rating count
            if old_rating == "like":
                agent.likes_count = max(0, agent.likes_count - 1)
            else:
                agent.dislikes_count = max(0, agent.dislikes_count - 1)

            # Update rating
            existing_rating.rating = request.rating
            await existing_rating.save()

            # Increment new rating count
            if request.rating == "like":
                agent.likes_count += 1
            else:
                agent.dislikes_count += 1

            message = "Rating updated successfully"
        else:
            # Create new rating
            new_rating = AgentRating(agent_id=str(agent_uuid), user_id=request.user_id, rating=request.rating)
            await new_rating.insert()

            # Increment rating count
            if request.rating == "like":
                agent.likes_count += 1
            else:
                agent.dislikes_count += 1

            message = "Rating added successfully"

        await agent.save()

        return AgentResponse(
            success=True,
            message=message,
            data={
                "agent_id": str(agent.id),
                "likes_count": agent.likes_count,
                "dislikes_count": agent.dislikes_count,
                "user_rating": request.rating,
            },
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to rate agent: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to rate agent")


@agents_public_router.delete("/public/{agent_id}/rate", response_model=AgentResponse)
async def remove_agent_rating(agent_id: str, user_id: str):
    """
    Remove a user's rating from an agent.

    Args:
        agent_id: UUID of the agent
        user_id: User identifier

    Returns:
        Updated rating counts
    """
    try:
        from src.models_mongo.agent_rating import AgentRating

        # Convert string to UUID
        try:
            agent_uuid = uuid.UUID(agent_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")

        # Get agent
        agent = await Agent.find_one(Agent.id == str(agent_uuid), Agent.is_public == True)  # noqa: E712

        if not agent:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Public agent with ID '{agent_id}' not found"
            )

        # Find and delete rating
        rating = await AgentRating.find_one(AgentRating.agent_id == str(agent_uuid), AgentRating.user_id == user_id)

        if not rating:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rating not found")

        # Decrement rating count
        if rating.rating == "like":
            agent.likes_count = max(0, agent.likes_count - 1)
        else:
            agent.dislikes_count = max(0, agent.dislikes_count - 1)

        await rating.delete()
        await agent.save()

        return AgentResponse(
            success=True,
            message="Rating removed successfully",
            data={"agent_id": str(agent.id), "likes_count": agent.likes_count, "dislikes_count": agent.dislikes_count},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to remove rating: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to remove rating")
