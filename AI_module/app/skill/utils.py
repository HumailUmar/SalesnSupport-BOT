"""SKILL.md frontmatter parsing and small skill-file helpers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.mongo.documents.skill import Skill


def _skill_dir_from_path(path: str | Path | None) -> Path | None:
    if not path:
        return None
    p = Path(path)
    if p.is_file() and p.name.lower() == "skill.md":
        return p.parent
    if p.is_dir():
        return p
    return None


def has_executable_script(skill_path: str | None) -> bool:
    directory = _skill_dir_from_path(skill_path)
    if directory is None:
        return False
    return (directory / "handler.py").is_file()


def _parse_scalar(value: str) -> Any:
    if not value:
        return ""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in ("null", "none", "~"):
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return float(value)
    return value


def _parse_simple_frontmatter(lines: list[str]) -> dict[str, Any]:
    """Flat `key: value` frontmatter; a value starting with `{`/`[` is parsed as
    JSON (collecting following lines until brackets balance) so simple SKILL.md
    files can declare e.g. `parameters: {...}` without a YAML dependency."""
    result: dict[str, Any] = {}
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, _, rest = line.partition(":")
        key = key.strip()
        value_raw = rest.strip()
        if not key:
            i += 1
            continue
        if value_raw and value_raw[0] in "{[":
            collected = value_raw
            depth = (
                collected.count("{")
                + collected.count("[")
                - collected.count("}")
                - collected.count("]")
            )
            j = i
            while depth > 0 and j + 1 < n:
                j += 1
                collected += "\n" + lines[j]
                depth += (
                    lines[j].count("{")
                    + lines[j].count("[")
                    - lines[j].count("}")
                    - lines[j].count("]")
                )
            try:
                result[key] = json.loads(collected)
            except (json.JSONDecodeError, ValueError):
                result[key] = value_raw
            i = j + 1
            continue
        result[key] = _parse_scalar(value_raw)
        i += 1
    return result


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a SKILL.md file into (frontmatter dict, remaining body text)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text
    frontmatter = _parse_simple_frontmatter(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return frontmatter, body


def read_skill_md_body(skill_md_path: str | Path) -> str:
    text = Path(skill_md_path).read_text(encoding="utf-8")
    _, body = split_frontmatter(text)
    return body.strip()


def get_prompt_body(skill: Skill) -> str:
    """DB-cached prompt_body if present, else re-read from disk."""
    cfg = skill.config or {}
    cached = cfg.get("prompt_body")
    if isinstance(cached, str) and cached.strip():
        return cached.strip()
    if skill.path:
        try:
            skill_md = Path(skill.path)
            if skill_md.is_file():
                return read_skill_md_body(skill_md)
        except OSError:
            return ""
    return ""
