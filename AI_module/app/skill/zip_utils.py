"""Safe SKILL.md zip extraction (path-traversal-hardened).

Unlike naive `ZipFile.extractall`, every member is resolved and verified to
stay inside the destination directory before being written — entries with
`..`, absolute paths, or drive letters are rejected outright rather than
silently skipped or partially extracted.
"""

from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path
from typing import Any

from app.skill.utils import split_frontmatter


def _find_skill_md_entry(zf: zipfile.ZipFile) -> str:
    names = [n for n in zf.namelist() if n and not n.endswith("/")]
    skill_md = next((n for n in names if Path(n).name.lower() == "skill.md"), None)
    if not skill_md:
        raise ValueError("zip archive does not contain SKILL.md")
    return skill_md


def _safe_member_path(name: str, dest_root: Path) -> Path | None:
    normalized = name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or ":" in normalized:
        return None
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    target = dest_root.joinpath(*parts)
    try:
        target.resolve().relative_to(dest_root.resolve())
    except ValueError:
        return None
    return target


def read_skill_meta_from_zip(content: bytes) -> dict[str, Any]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError("uploaded file is not a valid zip") from e

    skill_md_name = _find_skill_md_entry(zf)
    try:
        raw = zf.read(skill_md_name).decode("utf-8", errors="replace")
    except Exception as e:
        raise ValueError(f"failed to read SKILL.md from zip: {e}") from e

    frontmatter, _ = split_frontmatter(raw)
    parts = skill_md_name.replace("\\", "/").split("/")
    folder_hint = parts[-2] if len(parts) > 1 else ""

    return {
        "name": str(frontmatter.get("name") or "").strip(),
        "description": str(frontmatter.get("description") or "").strip(),
        "folder_hint": folder_hint,
    }


def extract_skill_zip(content: bytes, target_dir: Path) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError("uploaded file is not a valid zip") from e

    skill_md_name = _find_skill_md_entry(zf)
    prefix = ""
    parts = skill_md_name.replace("\\", "/").split("/")
    if len(parts) > 1:
        prefix = "/".join(parts[:-1]) + "/"

    dest_root = target_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    members = [n for n in zf.namelist() if n and not n.endswith("/")]
    if not members:
        raise ValueError("zip archive is empty")

    extracted_any = False
    for name in members:
        rel = name
        if prefix:
            if not rel.startswith(prefix):
                # Entry outside the SKILL.md's folder — skip rather than
                # scatter stray top-level files into the tenant skill dir.
                continue
            rel = rel[len(prefix) :]
        if not rel:
            continue

        dest_path = _safe_member_path(rel, dest_root)
        if dest_path is None:
            raise ValueError(f"unsafe path in zip archive: {name}")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(name) as src, open(dest_path, "wb") as out:
            shutil.copyfileobj(src, out)
        extracted_any = True

    if not extracted_any:
        raise ValueError("zip archive did not contain any files to extract")
