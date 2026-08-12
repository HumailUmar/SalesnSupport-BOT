"""Workspace execution mode enum."""

from __future__ import annotations

from enum import Enum


class WorkspaceMode(str, Enum):
    LOCAL = "local"
    CONTAINER = "container"
