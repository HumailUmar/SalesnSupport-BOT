"""Support Bot Script §6 proactive milestone outreach.

*"When key order milestone events occur in the CRM, the system triggers an
automatic message to the client without them needing to ask."* Engine Room owns
the WHEN; this module owns the WHAT.

The bug these guard against was live and silent: any `template_name` other
than the two special-cased ones fell through to a debug renderer, so a
milestone event would have sent the client
``"file_ready: order_id=123, service=Dissertation"`` — a machine-readable
string, unsolicited, in their chat.

Pure unit tests — the renderer is a pure function of (template, variables,
config). `CustomerConfig` is instantiated as a plain pydantic model.
"""

from __future__ import annotations

import pytest

from app.api.engine_room_bridge import (
    MILESTONE_ALIASES,
    MILESTONE_TEMPLATE_FIELDS,
    _render_milestone_text,
    _service_label,
    is_known_milestone,
)
from app.mongo.documents.customer import CustomerConfig


def _config(**kwargs) -> CustomerConfig:
    kwargs.setdefault("name", "DSS")
    kwargs.setdefault("user_id", "user-1")
    return CustomerConfig(**kwargs)


# ─── The four milestones render the script's own wording ───────────────


@pytest.mark.parametrize(
    "template,expected_fragment",
    [
        ("file_ready", "is ready. Please check your app"),
        ("submission_confirmed", "Your submission has been confirmed."),
        ("results_available", "Your results are now available."),
        ("revision_ready", "Your revised file is ready following the feedback"),
    ],
)
def test_each_milestone_renders_its_scripted_default(template, expected_fragment):
    text = _render_milestone_text(template, {"service": "Dissertation"}, _config())

    assert text is not None
    assert expected_fragment in text
    assert "{service}" not in text


def test_service_placeholder_is_filled_from_the_variables():
    text = _render_milestone_text(
        "file_ready", {"service": "Marketing Assignment"}, _config()
    )

    assert text.startswith("Your Marketing Assignment is ready.")


@pytest.mark.parametrize("key", ["service", "service_name", "task_name", "task", "order_name"])
def test_any_of_the_service_aliases_fills_the_placeholder(key):
    assert _service_label({key: "Finance Essay"}) == "Finance Essay"


def test_missing_service_falls_back_to_a_neutral_word_not_an_empty_string():
    """"Your is ready." is worse than a slightly generic sentence, and this
    message is unsolicited."""
    text = _render_milestone_text("file_ready", {}, _config())

    assert "Your order is ready." in text
    assert "Your  is ready" not in text


# ─── Aliases ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "alias,canonical",
    sorted(MILESTONE_ALIASES.items()),
)
def test_aliases_resolve_to_their_canonical_milestone(alias, canonical):
    """A milestone's name in a CRM is not a wire contract; getting it slightly
    wrong must not silently produce nothing."""
    assert is_known_milestone(alias) is True

    aliased = _render_milestone_text(alias, {"service": "X"}, _config())
    direct = _render_milestone_text(canonical, {"service": "X"}, _config())
    assert aliased == direct


# ─── Per-product configuration (§11.4) ─────────────────────────────────


def test_a_products_own_wording_wins():
    text = _render_milestone_text(
        "file_ready",
        {"service": "Report"},
        _config(outreach_file_ready_message="Ready! Your {service} is waiting."),
    )

    assert text == "Ready! Your Report is waiting."


def test_a_blanked_template_returns_none_but_stays_a_known_milestone():
    """The distinction the endpoint depends on: a blank template is a product
    switching that milestone OFF (a 200 with `skipped`), which is not the same
    as an unrecognised template name (a 400)."""
    config = _config(outreach_file_ready_message="   ")

    assert _render_milestone_text("file_ready", {}, config) is None
    assert is_known_milestone("file_ready") is True


def test_missing_config_object_is_not_a_crash():
    assert _render_milestone_text("file_ready", {}, None) is None


# ─── Unknown templates ─────────────────────────────────────────────────


@pytest.mark.parametrize("template", ["bogus_template", "", "order_shipped", "file-ready"])
def test_unknown_templates_are_not_milestones(template):
    """The caller turns this into a 400. Previously they were rendered as
    `"<name>: k=v, k=v"` and sent to the client."""
    assert is_known_milestone(template) is False
    assert _render_milestone_text(template, {"order_id": 123}, _config()) is None


def test_every_declared_milestone_has_a_backing_config_field():
    """Guards a typo in the table: a template whose field does not exist on
    `CustomerConfig` would silently render as None, i.e. permanently disabled."""
    config = _config()
    for template, field in MILESTONE_TEMPLATE_FIELDS.items():
        assert hasattr(config, field), f"{template} -> missing field {field}"
        assert str(getattr(config, field)).strip(), f"{template} -> empty default"
