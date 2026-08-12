"""Discover skills from skills_dir/extra_skills_dirs (+ optional tenant dir)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from loguru import logger

from app.core.skills_paths import iter_skills_roots
from app.skill.utils import split_frontmatter
from app.workspace.paths import tenant_skills_dir


class SkillLoader:
    def __init__(self, user_id: str | None = None) -> None:
        self.user_id = user_id

    def _roots(self) -> list[Path]:
        roots = list(iter_skills_roots())
        if self.user_id:
            roots.append(tenant_skills_dir(self.user_id))
        return roots

    def scan_skills(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for root in self._roots():
            if not root.is_dir():
                continue
            try:
                skill_dirs = sorted(
                    (p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name
                )
            except OSError:
                continue
            for skill_dir in skill_dirs:
                skill_md = skill_dir / "SKILL.md"
                if not skill_md.is_file():
                    continue
                try:
                    data = self._parse_skill_md(skill_md)
                except Exception as e:
                    logger.warning(f"Failed to parse skill {skill_md}: {e}")
                    continue
                name = data.get("name")
                if not name or name in seen:
                    continue
                seen.add(name)
                results.append(data)
        return results

    def _parse_skill_md(self, skill_md: Path) -> dict[str, Any]:
        text = skill_md.read_text(encoding="utf-8")
        frontmatter, body = split_frontmatter(text)
        name = str(frontmatter.get("name") or skill_md.parent.name).strip()
        description = str(frontmatter.get("description") or "").strip()
        skill_type = str(frontmatter.get("type") or "tool").strip().lower() or "tool"
        config: dict[str, Any] = {}
        for key in ("parameters", "scope", "tools"):
            if key in frontmatter:
                config[key] = frontmatter[key]
        prompt_body = body.strip()
        if prompt_body:
            config["prompt_body"] = prompt_body
        return {
            "name": name,
            "description": description,
            "type": skill_type,
            "path": str(skill_md.resolve()),
            "config": config,
        }
