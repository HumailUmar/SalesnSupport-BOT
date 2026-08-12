"""AgentPublicProfile service — manage agent public landing page data."""

import logging
import re
from uuid import UUID

from src.models_mongo.agent import Agent
from src.models_mongo.agent_pricing import AgentPricing
from src.models_mongo.agent_public_profile import AgentPublicProfile
from src.models_mongo.creator_profile import CreatorProfile

logger = logging.getLogger(__name__)


class AgentPublicProfileService:
    """Service for managing agent public profiles (landing pages)."""

    @staticmethod
    def _slugify(text: str) -> str:
        """Convert text to URL-friendly slug."""
        text = text.lower().strip()
        text = re.sub(r"[^\w\s-]", "", text)
        text = re.sub(r"[\s_-]+", "-", text)
        text = re.sub(r"^-+|-+$", "", text)
        return text[:90]  # Leave room for dedup suffix

    @staticmethod
    async def generate_slug(base_name: str, exclude_id: UUID | None = None) -> str:
        """Generate unique slug from base name. Deduplicates with -2, -3, etc."""
        base = AgentPublicProfileService._slugify(base_name) or "agent"
        candidate = base
        counter = 2
        while True:
            existing = await AgentPublicProfile.find_one(AgentPublicProfile.slug == candidate)
            if existing is None or (exclude_id and existing.id == str(exclude_id)):
                return candidate
            candidate = f"{base}-{counter}"
            counter += 1

    @staticmethod
    async def get_by_slug(slug: str) -> AgentPublicProfile | None:
        """Get a public profile by slug (no auth required)."""
        return await AgentPublicProfile.find_one(AgentPublicProfile.slug == slug)

    @staticmethod
    async def upsert_profile(agent_id: UUID, tenant_id: UUID, data: dict) -> AgentPublicProfile:
        """Create or update the public profile for an agent."""
        profile = await AgentPublicProfile.find_one(AgentPublicProfile.agent_id == str(agent_id))

        if profile is None:
            # Fetch agent name for slug generation
            agent = await Agent.get(str(agent_id))
            base_name = data.get("slug") or (agent.agent_name if agent else str(agent_id))
            slug = await AgentPublicProfileService.generate_slug(base_name)
            profile = AgentPublicProfile(agent_id=str(agent_id), tenant_id=str(tenant_id), slug=slug)
            await profile.insert()

        # If caller provided a custom slug, validate + update it
        if "slug" in data and data["slug"] != profile.slug:
            new_slug = AgentPublicProfileService._slugify(data["slug"])
            if new_slug:
                existing = await AgentPublicProfileService.get_by_slug(new_slug)
                if existing and existing.id != profile.id:
                    raise ValueError(f"Slug '{new_slug}' is already taken")
                profile.slug = new_slug

        # Update fields
        updatable = [
            "tagline",
            "long_description",
            "hero_image_url",
            "preview_video_url",
            "gallery_images",
            "example_conversations",
            "creator_bio",
            "creator_display_name",
            "seo_title",
            "seo_description",
            "og_image_url",
            "cta_label",
            "accent_color",
        ]
        for field in updatable:
            if field in data:
                setattr(profile, field, data[field])

        await profile.save()
        return profile

    @staticmethod
    async def publish_profile(agent_id: UUID, tenant_id: UUID) -> AgentPublicProfile:
        """Publish a profile. Validates agent.is_public=True first."""
        # Check agent is public
        agent = await Agent.find_one(Agent.id == str(agent_id), Agent.tenant_id == str(tenant_id))
        if agent is None:
            raise ValueError("Agent not found")
        if not agent.is_public:
            raise ValueError("Agent must be set to public before publishing landing page")

        profile = await AgentPublicProfile.find_one(
            AgentPublicProfile.agent_id == str(agent_id),
            AgentPublicProfile.tenant_id == str(tenant_id),
        )
        if profile is None:
            raise ValueError("Public profile not found. Create the profile first.")

        profile.is_published = True
        await profile.save()
        return profile

    @staticmethod
    async def get_public_profile_full(slug: str) -> dict | None:
        """Get full public profile data: agent + profile + creator + pricing."""
        profile = await AgentPublicProfile.find_one(
            AgentPublicProfile.slug == slug,
            AgentPublicProfile.is_published == True,  # noqa: E712
        )
        if profile is None:
            return None

        # Load agent
        agent = await Agent.get(profile.agent_id)

        # Load pricing
        pricing = await AgentPricing.find_one(AgentPricing.agent_id == profile.agent_id)

        # Load creator profile
        creator = await CreatorProfile.find_one(CreatorProfile.tenant_id == profile.tenant_id)

        return {
            "profile": profile,
            "agent": agent,
            "pricing": pricing,
            "creator": creator,
        }

    @staticmethod
    async def increment_view_count(slug: str) -> None:
        """Increment view count for a profile."""
        profile = await AgentPublicProfile.find_one(AgentPublicProfile.slug == slug)
        if profile is not None:
            profile.view_count = (profile.view_count or 0) + 1
            await profile.save()
