"""Pydantic schemas for speech-to-text (STT) config and transcription."""

from pydantic import BaseModel


class SpeechConfigResponse(BaseModel):
    enabled: bool
    provider: str
    browser_fallback: bool
    max_audio_mb: int
    language: str


class TranscribeResponse(BaseModel):
    text: str
    provider: str
