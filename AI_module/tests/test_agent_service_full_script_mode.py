"""``agent_service._initial_full_script_mode`` -- decides whether a BRAND NEW
CustomerConfig auto-enables full-script mode. Pure unit tests, no Mongo/HTTP
needed: it's a plain function over a Pydantic schema object.

Closes the gap found 2026-08-06: `full_script_mode` defaulted to False with
nothing to ever flip it, so a new tenant silently ran the old academic
pipeline even after `full_script` correctly round-tripped. See
`GENERIC_IMPLEMENTATION_TRACKER.md` for the full incident record.
"""
from __future__ import annotations

from app.schemas.agent import CustomerConfigCreate
from app.services.agent_service import _initial_full_script_mode


def _create_data(**overrides) -> CustomerConfigCreate:
    overrides.setdefault("name", "Test Product")
    return CustomerConfigCreate(**overrides)


def test_explicit_true_is_always_respected():
    data = _create_data(full_script_mode=True)
    assert _initial_full_script_mode(data) is True


def test_explicit_false_is_always_respected_even_with_a_script():
    """An explicit False must never be overridden, even if a script and a
    bot link are both present -- explicit beats inferred."""
    data = _create_data(
        full_script_mode=False,
        full_script="## Persona\nHello.",
        engine_room_bot_id="bot-1",
    )
    assert _initial_full_script_mode(data) is False


def test_auto_enables_when_script_and_bot_link_both_present_and_unset():
    data = _create_data(
        full_script_mode=None,
        full_script="## Persona\nHello.",
        engine_room_bot_id="bot-1",
    )
    assert _initial_full_script_mode(data) is True


def test_does_not_auto_enable_without_a_bot_link():
    """A script with no linked bot can't run full-script mode reliably
    (pricing/scenario/payment calls need bot_id scoping) -- must stay off."""
    data = _create_data(full_script_mode=None, full_script="## Persona\nHello.", engine_room_bot_id=None)
    assert _initial_full_script_mode(data) is False


def test_does_not_auto_enable_without_a_script():
    """A bot link alone (no script yet) must not auto-enable -- there'd be
    nothing to run on, and the bot would just show the FullScriptUnavailable
    holding message for every turn."""
    data = _create_data(full_script_mode=None, full_script=None, engine_room_bot_id="bot-1")
    assert _initial_full_script_mode(data) is False


def test_does_not_auto_enable_on_blank_script():
    """Whitespace-only counts as no script -- must not auto-enable off an
    empty string Engine Room might send for a not-yet-authored bot."""
    data = _create_data(full_script_mode=None, full_script="   ", engine_room_bot_id="bot-1")
    assert _initial_full_script_mode(data) is False


def test_default_is_false_when_nothing_is_set():
    """Every existing caller (this module's own demo/seed tooling, the rest
    of the test suite) that never mentions any of these three fields must
    see EXACTLY the old default -- zero behaviour change for them."""
    data = _create_data()
    assert _initial_full_script_mode(data) is False
