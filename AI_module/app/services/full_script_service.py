"""Access to the Full Script driving a bot's entire behavior in full-script
mode (see ``FULL_SCRIPT_MIGRATION_PLAN.md`` and Engine Room's "AI_module
Generic SaaS Refactor Brief", item 1, 2026-08-06).

**Contract, as clarified by Engine Room's brief (superseding this module's
earlier, incorrect assumption below):** Engine Room does not expose a
pull-based fetch endpoint for the Full Script. It PUSHES ``full_script`` as a
field on every ``POST``/``PUT /api/agents/customer-configs`` call -- the
complete, admin-authored operating document (persona, negotiation ladder,
pricing/fee rules, instalment rules, escalation config) assembled as one
Markdown string, or an admin's own hand-edited text saved verbatim in their
Full Script editor. It is stored directly on ``CustomerConfig.full_script``
(``services/agent_service.py``'s create/update handlers) and simply read from
there -- no HTTP call, no cache, no TTL, no staleness window. There is
nothing to go stale: ``customer_config`` is already the freshly loaded
document for this turn, exactly like every other field on it.

This module previously fetched the script via a separate
``CrmClient.get_full_script()`` call with an in-process per-``engine_room_
bot_id`` TTL cache, refetching on session-idle-gap/explicit-invalidation/TTL
per the original migration plan. That design assumed Engine Room exposed a
pull-based ``GET .../bots/{bot_id}/full-script`` endpoint, which their brief
does not mention at all -- the real contract is push-based, and simpler. This
rewrite keeps the same public function signature (``get_full_script(...,
force_refresh=...)``, ``invalidate(...)``) so call sites (``bot/full_script_
engine.py``, ``app/cli``) don't need to change, but both are now no-ops with
respect to caching: there is no cache left to force-refresh or invalidate.

Treat the returned text as an OPAQUE STRING throughout -- Engine Room
explicitly warns it can now be arbitrary admin-hand-edited content, not only
their generated format: "Do not parse it expecting fixed section headings."
Structural reading ("Stage 1, Stage 2...") is the LLM's own job per
``bot/system_prompt.py::CORE_SYSTEM_PROMPT``, not this module's, exactly as
before.
"""
from __future__ import annotations

from app.mongo.documents.customer import CustomerConfig

__all__ = ["get_full_script", "invalidate", "FullScriptUnavailable"]


class FullScriptUnavailable(Exception):
    """Raised when this bot cannot run in full-script mode right now --
    its ``CustomerConfig.full_script`` is empty. Callers must not substitute
    any local default for a missing script; the single-source-of-truth rule
    means "no script" is a real error state, not a reason to improvise.
    """


async def get_full_script(
    customer_config: CustomerConfig,
    *,
    force_refresh: bool = False,
) -> str:
    """Return this bot's current Full Script.

    ``force_refresh`` is accepted only for call-site compatibility with the
    previous fetch-based design (see module docstring) and is a no-op here:
    ``customer_config.full_script`` is already current, since the document
    itself is loaded fresh every turn -- there is no separate cache that
    could be stale in the first place.

    Raises :class:`FullScriptUnavailable` when the field is empty or unset.
    Never returns a fabricated or default script.
    """
    script = (getattr(customer_config, "full_script", None) or "").strip()
    if not script:
        raise FullScriptUnavailable(
            f"CustomerConfig {getattr(customer_config, 'id', None)!r} has no "
            "full_script text stored -- cannot run in full-script mode. "
            "Engine Room sends this on every customer-config create/update; "
            "if it's genuinely missing, the bot needs its Full Script "
            "authored/saved on the Engine Room side first."
        )
    return script


def invalidate(engine_room_bot_id: str) -> None:
    """No-op, kept for call-site compatibility (see module docstring).

    There is no cache left to invalidate under the push-based contract --
    every ``CustomerConfig`` save already carries the current script, and
    every turn reads the freshly loaded document. The explicit
    change-signal path this was originally written for (a webhook Engine
    Room would call on an out-of-band script edit) is unnecessary under the
    real contract and was never built.
    """
    return None
