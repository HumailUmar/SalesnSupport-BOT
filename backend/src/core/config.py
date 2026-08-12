"""
Core config module - Re-exports from src.config.settings for backward compatibility.
"""

from src.config.settings import Settings, settings

__all__ = ["Settings", "settings"]
