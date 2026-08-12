"""server_ops shell command allowlist: validation + chat output formatting.

Security-sensitive: this allowlist gates which literal shell commands a
server_ops skill (e.g. mchat-ops `run`) may execute. normalize_allowlist_entries
never silently widens permissions — malformed/dangerous entries raise
ValueError (rejecting the whole update) rather than being coerced or dropped
silently into a partially-valid list.
"""

from __future__ import annotations

import re

_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_SHELL_METACHARACTERS = (";", "|", "&", "$", "`", "\n", "\r", ">", "<")
_MAX_OUTPUT_CHARS = 3000
_MAX_ENTRIES = 50


def normalize_allowlist_entries(raw: list[dict] | None) -> list[dict]:
    """Validate/sanitize server_ops_shell_allowlist entries.

    Entry shape: {"id": str, "command": str, "label"?: str, "description"?: str,
    "args_pattern"?: str (regex validating any extra args a caller may supply)}.
    Entries are literal allowlisted commands, not shell strings — command must
    not contain shell metacharacters, and args_pattern (if present) must be a
    valid regex. Missing/None input => empty allowlist (deny all). Malformed
    input raises ValueError rather than being silently dropped/widened.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("server_ops_shell_allowlist must be a list")

    normalized: list[dict] = []
    seen_ids: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each server_ops_shell_allowlist entry must be an object")

        entry_id = str(item.get("id") or "").strip()
        command = str(item.get("command") or "").strip()

        if not entry_id or not _ID_RE.match(entry_id):
            raise ValueError(
                f"invalid shell allowlist id: {entry_id!r} "
                "(use letters, digits, '_' or '-', max 64 chars)"
            )
        if not command:
            raise ValueError(f"shell allowlist entry '{entry_id}' is missing 'command'")
        if any(ch in command for ch in _SHELL_METACHARACTERS):
            raise ValueError(
                f"shell allowlist entry '{entry_id}' command must not contain "
                "shell metacharacters (; | & $ ` > <)"
            )
        if entry_id in seen_ids:
            continue
        seen_ids.add(entry_id)

        entry: dict = {"id": entry_id, "command": command}
        label = item.get("label")
        if label:
            entry["label"] = str(label).strip()
        description = item.get("description")
        if description:
            entry["description"] = str(description).strip()
        args_pattern = item.get("args_pattern")
        if args_pattern:
            pattern = str(args_pattern).strip()
            try:
                re.compile(pattern)
            except re.error as e:
                raise ValueError(
                    f"shell allowlist entry '{entry_id}' has an invalid args_pattern: {e}"
                ) from e
            entry["args_pattern"] = pattern

        normalized.append(entry)
        if len(normalized) >= _MAX_ENTRIES:
            break

    return normalized


def format_command_output_message(
    command: str, stdout: str, stderr: str, exit_code: int
) -> str:
    icon = "✅" if exit_code == 0 else "❌"
    parts = [f"{icon} **command**: `{command}` (exit {exit_code})"]

    out = (stdout or "").strip()
    if out:
        if len(out) > _MAX_OUTPUT_CHARS:
            out = out[:_MAX_OUTPUT_CHARS] + "\n…"
        parts.append(f"```text\n{out}\n```")

    err = (stderr or "").strip()
    if err:
        if len(err) > _MAX_OUTPUT_CHARS:
            err = err[:_MAX_OUTPUT_CHARS] + "\n…"
        parts.append(f"**stderr**\n```text\n{err}\n```")

    if not out and not err:
        parts.append("_(no output)_")

    return "\n".join(parts)
