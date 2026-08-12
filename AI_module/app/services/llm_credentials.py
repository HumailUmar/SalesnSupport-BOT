"""Resolve LLM API keys from config, environment, or fallbacks."""

from __future__ import annotations

from loguru import logger

from app.core.config import settings
from app.mongo.documents.ai_config import AIConfig


def is_usable_api_key(key: str | None) -> bool:
    k = (key or "").strip()
    if len(k) < 8:
        return False
    if "*" in k:
        return False
    if k.lower() in ("not-needed", "your-api-key", "sk-xxx", "changeme"):
        return False
    return True


def provider_env_api_key(provider: str) -> str:
    p = (provider or "").lower()
    env_map = {
        "openai": settings.openai_api_key,
        "openai-compatible": settings.openai_api_key,
        "anthropic": settings.anthropic_api_key,
        "google": settings.google_api_key,
        "groq": settings.groq_api_key,
    }
    return (env_map.get(p) or "").strip()


def resolve_api_key(provider: str, configured: str | None) -> str:
    """Prefer DB key, then provider-specific env (e.g. DEEPSEEK_API_KEY)."""
    if is_usable_api_key(configured):
        return (configured or "").strip()
    env_key = provider_env_api_key(provider)
    if env_key:
        return env_key
    return (configured or "").strip()


def _apply_fallback_llm_config(
    target: AIConfig, source: AIConfig, api_key: str
) -> None:
    """Copy credentials; align provider/model when fallback differs (portal template stubs)."""
    src_provider = (source.provider or "").lower()
    tgt_provider = (target.provider or "").lower()
    if src_provider != tgt_provider:
        logger.warning(
            f"AI config {target.id} ({target.provider}/{target.model}) "
            f"inherits provider+model from {source.id} ({source.provider}/{source.model})"
        )
        target.provider = source.provider
        target.model = source.model
    target.api_key = api_key
    if source.api_base:
        target.api_base = source.api_base


async def ensure_ai_config_api_key(ai_config: AIConfig) -> AIConfig:
    """Fill missing/invalid api_key from env or another config for the same provider."""
    resolved = resolve_api_key(ai_config.provider, ai_config.api_key)
    if is_usable_api_key(resolved):
        if resolved != (ai_config.api_key or ""):
            ai_config.api_key = resolved
        return ai_config

    candidates = (
        AIConfig.find(
            AIConfig.provider == ai_config.provider,
            AIConfig.api_key != "",
            AIConfig.id != ai_config.id,
        )
        .sort(-AIConfig.is_default)
    )
    async for fallback in candidates:
        fb_key = resolve_api_key(fallback.provider, fallback.api_key)
        if is_usable_api_key(fb_key):
            logger.warning(
                f"AI config {ai_config.id} has no valid API key; "
                f"using key from config {fallback.id} ({fallback.provider})"
            )
            _apply_fallback_llm_config(ai_config, fallback, fb_key)
            return ai_config

    default_cfg = await AIConfig.find_one(
        AIConfig.is_default == True, AIConfig.api_key != ""  # noqa: E712
    )
    if default_cfg and default_cfg.id != ai_config.id:
        fb_key = resolve_api_key(default_cfg.provider, default_cfg.api_key)
        if is_usable_api_key(fb_key):
            logger.warning(
                f"AI config {ai_config.id} has no valid API key; "
                f"using default config {default_cfg.id} ({default_cfg.provider})"
            )
            _apply_fallback_llm_config(ai_config, default_cfg, fb_key)
            return ai_config

    return ai_config
