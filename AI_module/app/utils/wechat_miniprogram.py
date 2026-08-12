"""Rewrite weixin://dl/business/ scheme links into an HTTPS H5 bridge page.

The bridge page (frontend route /mini-program) reads the `url` query param
client-side and uses wx-open-launch-weapp (see app.services.wechat_jssdk_service)
to jump into the target mini program. Used as the fallback when a proper
wxaurl.cn URL Link cannot be generated (see app.services.miniprogram_link_service).
"""

from __future__ import annotations

import re
from urllib.parse import quote

from app.core.config import settings

_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_SCHEME_RE = re.compile(r"weixin://dl/business/\?[^\s\])<>\"']+")


def mini_program_bridge_url(weixin_url: str, *, label: str = "") -> str:
    base = (settings.mchat_public_base_url or "").strip().rstrip("/")
    query = f"url={quote(weixin_url or '', safe='')}"
    if label:
        query += f"&label={quote(label, safe='')}"
    path = f"/mini-program?{query}"
    return f"{base}{path}" if base else path


def rewrite_miniprogram_links(text: str) -> str:
    """Synchronous fallback rewrite (no URL Link API call) for markdown + raw scheme links."""
    updated = text or ""

    def _repl_md(match: re.Match[str]) -> str:
        label, url = match.group(1), match.group(2).strip()
        if not url.startswith("weixin://dl/business/"):
            return match.group(0)
        resolved = mini_program_bridge_url(url, label=label)
        if resolved.startswith("http"):
            return f"[{label}]({resolved})"
        return f"{label} {resolved}"

    updated = _MARKDOWN_LINK_RE.sub(_repl_md, updated)

    if "weixin://dl/business/" not in updated:
        return updated

    def _repl_scheme(match: re.Match[str]) -> str:
        return mini_program_bridge_url(match.group(0))

    return _SCHEME_RE.sub(_repl_scheme, updated)
