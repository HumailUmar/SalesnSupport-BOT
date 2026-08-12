"""Run a loaded skill's handler.py `execute(tool_name, args)` inside the
current workspace execution scope."""

from __future__ import annotations

import importlib.util
import inspect
import sys
import uuid
from pathlib import Path
from typing import Any

from app.mongo.documents.skill import Skill
from app.workspace.context import current_workspace_context


def _skill_directory(skill: Skill) -> Path | None:
    if not skill.path:
        return None
    p = Path(skill.path)
    if p.is_file() and p.name.lower() == "skill.md":
        return p.parent
    if p.is_dir():
        return p
    return None


async def execute_skill(skill: Skill, args: dict[str, Any]) -> Any:
    directory = _skill_directory(skill)
    if directory is None:
        return {"error": f"Skill '{skill.name}' has no resolvable directory"}

    handler_path = directory / "handler.py"
    if not handler_path.is_file():
        return {"error": f"Skill '{skill.name}' has no handler.py"}

    # Load fresh each call (not cached in sys.modules) so file-editor changes
    # take effect immediately; unique module name avoids collisions across
    # concurrently executing skills/tenants.
    module_name = f"_mchat_skill_{skill.id}_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, handler_path)
    if spec is None or spec.loader is None:
        return {"error": f"Skill '{skill.name}' handler could not be loaded"}

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as e:
        return {"error": f"Skill '{skill.name}' handler import failed: {e}"}
    finally:
        sys.modules.pop(module_name, None)

    execute_fn = getattr(module, "execute", None)
    if execute_fn is None or not callable(execute_fn):
        return {"error": f"Skill '{skill.name}' handler.py has no execute()"}

    # Optional extras for handlers that declare them; base contract stays
    # execute(tool_name, args) to match the app.cli-generated handler stub.
    kwargs: dict[str, Any] = {}
    try:
        params = inspect.signature(execute_fn).parameters
        if "config" in params:
            kwargs["config"] = skill.config or {}
        if "context" in params:
            kwargs["context"] = current_workspace_context()
    except (TypeError, ValueError):
        pass

    try:
        result = execute_fn(skill.name, dict(args or {}), **kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result
    except Exception as e:
        return {"error": f"Skill '{skill.name}' execution failed: {e}"}
