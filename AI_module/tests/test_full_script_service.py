"""``services/full_script_service.py`` -- reads ``CustomerConfig.full_script``
directly (Engine Room pushes it on every customer-config save; see that
module's own docstring for the contract this replaced). Pure unit tests:
``CustomerConfig`` constructs fine in-memory without a DB connection, the
same convention ``test_negotiation_offer_invariant.py`` already uses. No
HTTP/CrmClient involved at all anymore -- there is nothing left to
monkeypatch.
"""
from __future__ import annotations

import pytest

from app.mongo.documents.customer import CustomerConfig
from app.services import full_script_service


def _config(**overrides) -> CustomerConfig:
    overrides.setdefault("name", "Test Product")
    overrides.setdefault("user_id", "u1")
    return CustomerConfig(**overrides)


async def test_raises_when_full_script_empty():
    config = _config(full_script=None)
    with pytest.raises(full_script_service.FullScriptUnavailable):
        await full_script_service.get_full_script(config)


async def test_raises_when_full_script_blank_string():
    config = _config(full_script="   ")
    with pytest.raises(full_script_service.FullScriptUnavailable):
        await full_script_service.get_full_script(config)


async def test_returns_the_stored_script_verbatim():
    config = _config(full_script="# Persona / Identity\nHello.")
    result = await full_script_service.get_full_script(config)
    assert result == "# Persona / Identity\nHello."


async def test_does_not_require_engine_room_bot_id():
    """Delivery no longer depends on bot_id linkage at all -- the script
    arrives on the config payload itself, not via a bot_id-keyed fetch."""
    config = _config(full_script="script text", engine_room_bot_id=None)
    result = await full_script_service.get_full_script(config)
    assert result == "script text"


async def test_force_refresh_is_a_no_op():
    """No cache exists to bypass -- the flag is accepted only for call-site
    compatibility with the previous fetch-based design."""
    config = _config(full_script="script text")
    first = await full_script_service.get_full_script(config)
    second = await full_script_service.get_full_script(config, force_refresh=True)
    assert first == second == "script text"


async def test_reflects_the_current_field_value_every_call():
    """There is no cache to go stale -- mutating the field and calling again
    must see the new value immediately, unlike the old TTL-cached design."""
    config = _config(full_script="v1")
    first = await full_script_service.get_full_script(config)
    config.full_script = "v2"
    second = await full_script_service.get_full_script(config)
    assert first == "v1"
    assert second == "v2"


def test_invalidate_is_a_no_op():
    """No cache exists anymore; must not raise for any input."""
    full_script_service.invalidate("bot-1")
