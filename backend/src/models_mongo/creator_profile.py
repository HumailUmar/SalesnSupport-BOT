"""CreatorProfile model — public creator/developer profile."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class CreatorProfile(MongoBaseDocument):
    """Public creator/developer profile, one per tenant, for marketplace/monetization features."""

    tenant_id: Indexed(str, unique=True)  # type: ignore[valid-type]
    username: Indexed(str, unique=True)  # type: ignore[valid-type]
    display_name: str | None = None
    bio: str | None = None
    avatar_url: str | None = None
    banner_image_url: str | None = None
    website_url: str | None = None
    twitter_url: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    stripe_account_id: str | None = None
    stripe_onboarding_complete: bool = False
    is_public: bool = True
    total_earnings_credits: int = 0

    class Settings:
        name = "creator_profiles"
