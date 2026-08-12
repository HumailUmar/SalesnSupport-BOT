"""AgentPublicProfile Document model — public landing/marketing page data for an agent."""

from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class AgentPublicProfile(MongoBaseDocument):
    """Public landing/marketing page data for an agent (marketplace listing content)."""

    agent_id: Indexed(str, unique=True)
    tenant_id: Indexed(str)
    slug: Indexed(str, unique=True)
    tagline: str | None = None
    long_description: str | None = None
    hero_image_url: str | None = None
    preview_video_url: str | None = None
    gallery_images: list[Any] | None = None
    example_conversations: list[Any] | None = None
    creator_bio: str | None = None
    creator_display_name: str | None = None
    seo_title: str | None = None
    seo_description: str | None = None
    og_image_url: str | None = None
    cta_label: str | None = "Try it free"
    accent_color: str | None = None
    is_published: bool = False
    view_count: int = 0

    class Settings:
        name = "agent_public_profiles"
