"""CreatorProfile service — manage creator/developer public profiles."""

import logging
import re

from beanie.operators import In

from src.models_mongo.agent import Agent
from src.models_mongo.agent_public_profile import AgentPublicProfile
from src.models_mongo.creator_profile import CreatorProfile

logger = logging.getLogger(__name__)


class CreatorProfileService:
    """Service for managing creator profiles."""

    @staticmethod
    def _to_username(text: str) -> str:
        """Convert text to valid username (alphanumeric + underscores, max 50 chars)."""
        text = text.lower().strip()
        text = re.sub(r"[^a-z0-9_]", "_", text)
        text = re.sub(r"_+", "_", text).strip("_")
        return text[:45] or "creator"

    @staticmethod
    async def generate_username(base: str, exclude_id: str | None = None) -> str:
        """Generate unique username, deduplicating with _2, _3, etc."""
        base_uname = CreatorProfileService._to_username(base)
        candidate = base_uname
        counter = 2
        while True:
            conditions = [CreatorProfile.username == candidate]
            if exclude_id:
                conditions.append(CreatorProfile.id != str(exclude_id))
            existing = await CreatorProfile.find_one(*conditions)
            if existing is None:
                return candidate
            candidate = f"{base_uname}_{counter}"
            counter += 1

    @staticmethod
    async def get_by_username(username: str) -> CreatorProfile | None:
        return await CreatorProfile.find_one(CreatorProfile.username == username)

    @staticmethod
    async def get_by_tenant_id(tenant_id: str) -> CreatorProfile | None:
        return await CreatorProfile.find_one(CreatorProfile.tenant_id == str(tenant_id))

    @staticmethod
    async def upsert_profile(tenant_id: str, data: dict) -> CreatorProfile:
        """Create or update creator profile for a tenant."""
        profile = await CreatorProfile.find_one(CreatorProfile.tenant_id == str(tenant_id))

        is_new = profile is None
        if is_new:
            base = data.get("username") or data.get("display_name") or str(tenant_id)[:8]
            username = await CreatorProfileService.generate_username(base)
            profile = CreatorProfile(tenant_id=str(tenant_id), username=username)

        # Handle username update
        if "username" in data and data["username"] != profile.username:
            new_uname = CreatorProfileService._to_username(data["username"])
            existing = await CreatorProfileService.get_by_username(new_uname)
            if existing and existing.id != profile.id:
                raise ValueError(f"Username '{new_uname}' is already taken")
            profile.username = new_uname

        updatable = [
            "display_name",
            "bio",
            "avatar_url",
            "banner_image_url",
            "website_url",
            "twitter_url",
            "linkedin_url",
            "github_url",
            "is_public",
        ]
        for field in updatable:
            if field in data:
                setattr(profile, field, data[field])

        if is_new:
            await profile.insert()
        else:
            await profile.save()
        return profile

    @staticmethod
    async def get_public_creator_data(username: str) -> dict | None:
        """Get creator profile + published agents + stats."""
        creator = await CreatorProfileService.get_by_username(username)
        if creator is None or not creator.is_public:
            return None

        # Get published agent profiles for this tenant
        profiles = await AgentPublicProfile.find(
            AgentPublicProfile.tenant_id == creator.tenant_id,
            AgentPublicProfile.is_published == True,  # noqa: E712
        ).to_list()

        # Get agent names
        agent_ids = [p.agent_id for p in profiles]
        agents_data = {}
        if agent_ids:
            agents = await Agent.find(In(Agent.id, agent_ids)).to_list()
            agents_data = {a.id: a for a in agents}

        return {
            "creator": creator,
            "published_profiles": profiles,
            "agents": agents_data,
        }

    @staticmethod
    async def initiate_stripe_onboarding(tenant_id: str) -> str:
        """Start Stripe Connect onboarding. Returns onboarding URL."""
        import stripe

        profile = await CreatorProfileService.get_by_tenant_id(tenant_id)
        if profile is None:
            raise ValueError("Creator profile not found. Create a profile first.")

        import asyncio

        # Create Stripe Connect account if not yet created
        if not profile.stripe_account_id:
            account = await asyncio.to_thread(stripe.Account.create, type="express")
            profile.stripe_account_id = account["id"]
            await profile.save()

        # Create account link (onboarding URL)
        account_link = await asyncio.to_thread(
            stripe.AccountLink.create,
            account=profile.stripe_account_id,
            refresh_url="",  # Caller provides actual URLs at controller level
            return_url="",
            type="account_onboarding",
        )
        return account_link["url"]

    @staticmethod
    async def complete_stripe_onboarding(tenant_id: str, stripe_account_id: str) -> CreatorProfile:
        """Mark Stripe onboarding as complete."""
        profile = await CreatorProfileService.get_by_tenant_id(tenant_id)
        if profile is None:
            raise ValueError("Creator profile not found")
        profile.stripe_account_id = stripe_account_id
        profile.stripe_onboarding_complete = True
        await profile.save()
        return profile
