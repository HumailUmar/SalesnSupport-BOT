"""``bot/full_script_tools.py`` -- the pricing tool call full-script mode
uses, and the break-even clamp guardrail kept as a code-level safety net
(see FULL_SCRIPT_MIGRATION_PLAN.md §7). Pure unit tests: ``CrmClient``'s
transport methods are monkeypatched, no Mongo/HTTP needed.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from app.bot import full_script_tools
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.services.crm_client import CrmClient, CrmClientError


def _config(**overrides) -> CustomerConfig:
    overrides.setdefault("name", "Test Product")
    overrides.setdefault("user_id", "u1")
    overrides.setdefault("engine_room_bot_id", "bot-1")
    return CustomerConfig(**overrides)


def _conv(**overrides) -> Conversation:
    overrides.setdefault("id", str(uuid.uuid4()))
    overrides.setdefault("status", "ACTIVE")
    return Conversation(**overrides)


def _priced_conv(**overrides) -> Conversation:
    """``_conv()`` with the two preconditions ``execute_pricing_lookup``
    now hard-gates on (a resolvable region and a recorded deadline -- see
    that function's own comments for why) already satisfied, for tests
    whose subject is something else entirely. Mirrors
    ``tests/conftest.py::satisfied_intake_fields()``'s role for the
    pre-migration pipeline's own S1/S2 gates."""
    overrides.setdefault("client_region", "UAE")
    overrides.setdefault("confirmed_deadline_iso", "2026-08-26")
    return _conv(**overrides)


# ─── clamp_to_break_even ─────────────────────────────────────────────────


def test_clamp_below_break_even_raises_to_floor():
    amount, clamped = full_script_tools.clamp_to_break_even(500.0, 700.0)
    assert amount == 700.0
    assert clamped is True


def test_clamp_at_or_above_break_even_is_a_no_op():
    amount, clamped = full_script_tools.clamp_to_break_even(700.0, 700.0)
    assert (amount, clamped) == (700.0, False)
    amount, clamped = full_script_tools.clamp_to_break_even(900.0, 700.0)
    assert (amount, clamped) == (900.0, False)


def test_clamp_with_no_break_even_configured_is_a_no_op():
    amount, clamped = full_script_tools.clamp_to_break_even(500.0, None)
    assert (amount, clamped) == (500.0, False)


# ─── _client_region_for ──────────────────────────────────────────────────


def test_client_region_prefers_stored_region_over_phone():
    conv = _conv(client_region="International", client_phone="+971501234567")
    assert full_script_tools._client_region_for(conv) == "International"


def test_client_region_falls_back_to_phone_detection():
    conv = _conv(client_phone="+971501234567")
    assert full_script_tools._client_region_for(conv) == "UAE"


def test_client_region_none_when_nothing_known():
    conv = _conv()
    assert full_script_tools._client_region_for(conv) is None


# ─── execute_pricing_lookup ───────────────────────────────────────────────


async def test_single_task_lookup_calls_calculate_pricing(monkeypatch):
    captured = {}

    async def fake_calculate(self, **kwargs):
        captured.update(kwargs)
        return {
            "opening_price": 1500, "second_offer": 1400, "fixed_cost": 1300,
            "first_discount": 1200, "second_discount": 1100, "break_even": 900,
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "Leicester"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert result["break_even"] == 900
    assert captured["task_name"] == "Marketing Assignment"
    assert captured["client_region"] == "UAE"
    assert captured["university"] == "Leicester"


async def test_bundle_lookup_calls_calculate_bundle_pricing(monkeypatch):
    captured = {}

    async def fake_bundle(self, **kwargs):
        captured.update(kwargs)
        return {"opening_price": 3000}

    monkeypatch.setattr(CrmClient, "calculate_bundle_pricing", fake_bundle)
    config = _config()
    conv = _priced_conv()

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config,
        conversation=conv,
        arguments={"task_names": ["Assignment 1", "Assignment 2"]},
    )

    assert result["opening_price"] == 3000
    assert captured["task_names"] == ["Assignment 1", "Assignment 2"]


async def test_missing_task_returns_error_without_calling_backend(monkeypatch):
    called = {"n": 0}

    async def fake_calculate(self, **kwargs):
        called["n"] += 1
        return {}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={}
    )

    assert "error" in result
    assert called["n"] == 0


async def test_backend_failure_degrades_to_error_dict_not_raise(monkeypatch):
    async def failing(self, **kwargs):
        raise CrmClientError("no pricing rule matches", error_code="pricing_not_found", status_code=404)

    monkeypatch.setattr(CrmClient, "calculate_pricing", failing)
    config = _config()
    conv = _priced_conv()

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Unknown Task"}
    )

    assert result["error_code"] == "pricing_not_found"


async def test_pricing_lookup_requires_a_deadline_first(monkeypatch):
    """Live bug: the model quoted a price after only name+referral were
    known -- no deadline had been given or asked for at all, violating
    CORE_SYSTEM_PROMPT's "ESTABLISH THE DEADLINE BEFORE QUOTING" rule with
    nothing in code to stop it. Mirrors the identical, pre-existing gate on
    `execute_preview_instalment_plan`."""
    called = {"n": 0}

    async def fake_calculate(self, **kwargs):
        called["n"] += 1
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _conv(client_region="UAE")  # no confirmed_deadline_iso

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert result["error_code"] == "deadline_unresolved"
    assert called["n"] == 0  # never even reached Engine Room without a real deadline


async def test_pricing_lookup_requires_a_resolvable_region(monkeypatch):
    """Live bug: Engine Room's real /pricing/calculate REQUIRES client_region
    to be literally "UAE" or "International" -- a missing/null value 422s.
    A widget client with no phone-shaped identifier and no stated
    nationality has no way to resolve one; this must degrade to one clear
    error instead of a confusing transport-level 422."""
    called = {"n": 0}

    async def fake_calculate(self, **kwargs):
        called["n"] += 1
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _conv(confirmed_deadline_iso="2026-08-26")  # no phone, no nationality

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert result["error_code"] == "region_unresolved"
    assert called["n"] == 0


async def test_pricing_lookup_resolves_region_from_nationality_when_phone_fails(monkeypatch):
    captured = {}

    async def fake_calculate(self, **kwargs):
        captured.update(kwargs)
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _conv(confirmed_deadline_iso="2026-08-26", client_nationality="Pakistani")

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert captured["client_region"] == "International"
    assert conv.client_region == "International"  # sticky for later turns


async def test_pricing_lookup_rejects_a_wildcard_match_scoped_to_a_different_university(monkeypatch):
    """Live bug, verified directly against the real Engine Room backend: a
    FAST University client's task had no catalogue row for that exact
    university, the (None, None) wildcard fallback fired, and Engine Room
    returned a row explicitly scoped to a DIFFERENT, specific institution
    (University of Leicester) -- silently priced and, in the live test
    session, actually PAID as if it were FAST University pricing. Must be
    treated as unpriceable, never silently accepted."""
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 1200.0, "break_even_cost": 700.0,
            "university": "University of Leicester", "degree": "BSc",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "FAST University", "degree": "BSc"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Business Management Assignment"}
    )

    assert result["error_code"] == "pricing_university_mismatch"
    assert "error" in result


def test_intake_capture_reads_both_pricing_keys_out_of_one_sentence():
    """Live: the client opened with "i need help in Strategic Management
    doing MBA Strategic Management from ARU" -- task, degree and university
    all in the first sentence -- `client_attributes` was still `{}` several
    turns later, and the bot asked which university and which degree, was
    told "i already told you" twice, and asked again."""
    def cap(text, existing=None):
        conv = _conv(client_attributes=dict(existing or {}))
        full_script_tools.capture_intake_from_message(conv, text)
        attrs = conv.client_attributes or {}
        return attrs.get("university"), attrs.get("degree")

    assert cap("i need help in Strategic Management doing MBA "
               "Strategic Management from ARU") == ("ARU", "MBA")
    # The same sentence in the lowercase clients actually type. The acronym
    # branch is case-SENSITIVE on purpose (or `[A-Z]{2,6}` would make "at
    # home" a university), so lowercase needs its own path -- gated on a
    # degree being named in the same message, which is what the client's own
    # "doing X from Y" shape supplies.
    assert cap("i need help in startegic management doing mba strategic "
               "management from aru") == ("ARU", "MBA")
    assert cap("mba from aru") == ("ARU", "MBA")
    # Without a degree in the message there is no such evidence -- ask.
    assert cap("i heard from aru") == (None, None)
    # And short words that follow "from" naturally are never institutions.
    assert cap("i am doing mba from home") == (None, "MBA")
    assert cap("i am doing mba from dubai") == (None, "MBA")
    assert cap("i am doing dba at Cardiff Metropolitan University") == (
        "Cardiff Metropolitan University", "DBA")
    assert cap("bsc from University of Leicester") == ("University of Leicester", "BSC")

    # The REFERRAL answer uses the same preposition -- must not be mistaken
    # for an institution.
    assert cap("i came from your website") == (None, None)
    assert cap("salman and mr nabeel referred me") == (None, None)
    # A complaint is never a value (CLAUDE.md: "I already told you" is a
    # complaint, never an answer).
    assert cap("i already told you") == (None, None)

    # Never overwrites -- the model's own record_client_details wins, under
    # whatever key names it chose.
    assert cap("actually i am at FAST", {"university": "Middlesex University"}) == (
        "Middlesex University", None)
    assert cap("i am doing an MBA", {"degree_programme": "DBA"}) == (None, None)


async def test_pricing_lookup_persists_attributes_it_was_handed(monkeypatch):
    """The model can pass university/degree inline to the pricing tool
    without ever calling record_client_details -- live, the resulting quote
    carried `university: ARU` while `client_attributes` stayed `{}`, so the
    bot went on to ask for facts its own pricing call had just used."""
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 2000.0, "break_even_cost": 1300.0,
                "university": "ARU", "degree": "MBA"}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    conv = _priced_conv()

    await full_script_tools.execute_pricing_lookup(
        customer_config=_config(), conversation=conv,
        arguments={"task_name": "Strategic Management",
                   "attributes": {"university": "ARU", "degree": "MBA"}},
    )

    assert conv.client_attributes.get("university") == "ARU"
    assert conv.client_attributes.get("degree") == "MBA"


async def test_pricing_lookup_refuses_a_university_scoped_row_when_none_is_recorded(monkeypatch):
    """The same substitution, but with the client's university UNKNOWN --
    which the guard used to skip entirely (it was gated on `if university:`,
    assuming the only way to match the wrong row was to know the right one).

    Live transcript: the client said "Middlesex University and studying DBA
    Thesis"; the model never recorded the university, so the guard never
    ran, the relaxed fallback matched a row scoped to "Cardiff Metropolitan
    University", and AED 6,000 was quoted as though it were Middlesex
    pricing. The same client one conversation earlier, with the university
    correctly recorded, was properly refused -- so not knowing was strictly
    more dangerous than knowing. A row scoped to a specific institution says
    nothing about a client whose institution has not been established."""
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 6000.0, "break_even_cost": 3800.0,
            "university": "Cardiff Metropolitan University", "degree": "DBA",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"word count": "client does not know"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "DBA thesis"}
    )

    assert result["error_code"] == "pricing_university_unknown"
    # No price may reach the model, or it will quote it anyway.
    assert "opening_price" not in result


async def test_pricing_lookup_accepts_a_genuine_any_university_wildcard_row(monkeypatch):
    """A row with no specific university at all ("Any University") is a
    legitimate universal match, not a substitution -- must NOT be rejected
    by the mismatch guard."""
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 900.0, "break_even_cost": 550.0,
            "university": "Any University", "degree": "Any Degree",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "FAST University", "degree": "BSc"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert "error" not in result
    assert result["opening_price"] == 900.0


async def test_pricing_lookup_accepts_an_exact_university_match(monkeypatch):
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 900.0, "break_even_cost": 550.0,
            "university": "FAST University", "degree": "BSc",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "FAST University", "degree": "BSc"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert "error" not in result


async def test_pricing_lookup_mismatch_guard_tolerates_a_client_typo(monkeypatch):
    """Live incident: a client typed "university of lecester" (one letter
    missing) for a real "University of Leicester" row -- Engine Room's own
    fuzzy match resolved it correctly, but this guard's old naive
    ``matched_university.lower() != university.lower()`` string comparison
    couldn't tell "same university, client typo" apart from "genuinely
    different institution", rejected the match, and the model escalated to
    a human quoting the client's own typo as the reason. Must NOT be
    treated as a mismatch."""
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 1500.0, "break_even_cost": 900.0,
            "university": "University of Leicester", "degree": "BSc",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "university of lecester", "degree": "bsc"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv,
        arguments={"task_name": "Business Management Assignment"},
    )

    assert "error" not in result
    assert result["opening_price"] == 1500.0


async def test_pricing_lookup_mismatch_guard_still_rejects_a_real_different_university(monkeypatch):
    """Regression guard for the fix above: typo tolerance must not become
    blanket acceptance -- a genuinely different, real institution name is
    still rejected exactly as before."""
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 1200.0, "break_even_cost": 700.0,
            "university": "University of Leicester", "degree": "BSc",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "FAST University", "degree": "BSc"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv,
        arguments={"task_name": "Business Management Assignment"},
    )

    assert result["error_code"] == "pricing_university_mismatch"


async def test_pricing_lookup_reads_degree_from_a_synonym_key(monkeypatch):
    """Live incident: this bot's own Full Script asks "confirm your degree
    program", so the model (reasonably, following its own script's
    wording) saved the client's degree under the key `degree_programme` via
    record_client_details -- but the pricing lookup only ever read the
    literal key `degree`, silently dropping known information.
    `record_client_details`'s `details` argument deliberately has no fixed
    key list, so a short list of ordinary English synonyms is checked."""
    captured = {}

    async def fake_calculate(self, **kwargs):
        captured.update(kwargs)
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "FAST University", "degree_programme": "BSc"})

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert captured["degree"] == "BSc"


async def test_pricing_lookup_mismatch_guard_skipped_when_client_university_unknown(monkeypatch):
    """No specific university requested (``university=None``) -- nothing to
    compare against, so any row Engine Room returns is accepted as before."""
    async def fake_calculate(self, **kwargs):
        return {
            "opening_price": 1200.0, "break_even_cost": 700.0,
            "university": "University of Leicester", "degree": "BSc",
        }

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()  # no client_university on file

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Business Management Assignment"}
    )

    assert "error" not in result


async def test_pricing_lookup_captures_task_name_when_not_already_on_file(monkeypatch):
    """Live bug: the model reliably passes the correct task name to THIS
    tool (pricing depends on it) but never separately calls
    record_client_details with it, so `pending_order_task` stayed empty
    for the whole conversation and the order created at payment
    confirmation fell back to the generic "Order" placeholder."""
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert conv.pending_order_task == "Marketing Assignment"


async def test_pricing_lookup_never_overwrites_an_already_recorded_task(monkeypatch):
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(pending_order_task="Business Management Assignment")

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert conv.pending_order_task == "Business Management Assignment"


async def test_pricing_lookup_captures_joined_task_names_for_a_bundle(monkeypatch):
    async def fake_bundle(self, **kwargs):
        return {"opening_price": 3000.0, "break_even_cost": 2000.0}

    monkeypatch.setattr(CrmClient, "calculate_bundle_pricing", fake_bundle)
    config = _config()
    conv = _priced_conv()

    await full_script_tools.execute_pricing_lookup(
        customer_config=config,
        conversation=conv,
        arguments={"task_names": ["Assignment 1", "Assignment 2"]},
    )

    assert conv.pending_order_task == "Assignment 1, Assignment 2"


async def test_pricing_lookup_backfills_currency_from_product_default(monkeypatch):
    """Engine Room's real /pricing/calculate response carries no `currency`
    key at all -- without this, `negotiation_service.quote_currency` (used
    well beyond this module, including the shared payment-confirmation
    message) falls back to a bare "$" for every product, regardless of
    their actual configured currency."""
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 900.0, "break_even_cost": 550.0}  # no currency key

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config(default_currency="AED")
    conv = _priced_conv()

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert result["currency"] == "AED"
    assert conv.last_quoted_price["currency"] == "AED"


async def test_pricing_lookup_leaves_currency_alone_when_engine_room_provides_one(monkeypatch):
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 900.0, "break_even_cost": 550.0, "currency": "USD"}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config(default_currency="AED")
    conv = _priced_conv()

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert result["currency"] == "USD"


async def test_pricing_lookup_currency_unset_when_product_has_no_default(monkeypatch):
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()  # no default_currency
    conv = _priced_conv()

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert "currency" not in result


async def test_pricing_falls_back_to_any_university_when_specific_one_404s(monkeypatch):
    """Live bug: Engine Room's real /pricing/calculate 404s on an unmatched
    university (no server-side fuzzy match), but succeeds when university is
    omitted entirely (falls through to the catalogue's "Any University" row).
    Without this fallback, any client whose university isn't typed
    byte-for-byte as the catalogue has it gets told their task is
    unpriceable and escalated -- confirmed live for "FAST University"."""
    calls = []

    async def fake_calculate(self, **kwargs):
        calls.append(kwargs.get("university"))
        if kwargs.get("university") is not None:
            raise CrmClientError("not found", error_code="pricing_not_found", status_code=404)
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(client_attributes={"university": "FAST University"})

    result = await full_script_tools.execute_pricing_lookup(
        customer_config=config,
        conversation=conv,
        arguments={"task_name": "Marketing Assignment"},
    )

    assert result["opening_price"] == 900.0
    assert calls == ["FAST University", None]  # specific attempt first, then the fallback


async def test_pricing_result_is_cached_on_conversation_for_break_even_clamp(monkeypatch):
    """`execute_payment_link` reads the break-even floor from
    `conversation.last_quoted_price`, set here -- never from a number the
    model merely repeats. Regression guard for the cache actually being
    written with Engine Room's response VERBATIM (real key names, no
    remapping) -- the read side's own key-name bug (fixed alongside this
    test) would otherwise go unnoticed since the write side looked fine on
    its own."""
    async def fake_calculate(self, **kwargs):
        return {"opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert conv.last_quoted_price["break_even_cost"] == 550.0
    assert full_script_tools._current_break_even(conv) == 550.0


# ─── _current_break_even -- reads the REAL Engine Room response key ────────


def test_current_break_even_reads_the_real_backend_key():
    """Live bug: Engine Room's real /pricing/calculate response keys this
    `break_even_cost`, not `break_even` -- reading the wrong key made
    `_current_break_even` return None unconditionally, which
    `clamp_to_break_even` treats as "no floor configured" and silently
    disabled the ENTIRE break-even guardrail. Caught live: a client's AED
    300 counter-offer (floor was AED 550) was minted with no clamp at all."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    assert full_script_tools._current_break_even(conv) == 550.0


def test_current_break_even_falls_back_to_legacy_key_shape():
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even": 550.0}
    assert full_script_tools._current_break_even(conv) == 550.0


def test_current_break_even_none_when_no_quote_cached():
    conv = _conv()
    assert full_script_tools._current_break_even(conv) is None


# ─── execute_payment_link -- the actual clamp integration ──────────────────


async def test_payment_link_clamps_below_floor_amount_to_break_even(monkeypatch):
    """End-to-end reproduction of the live bug: a client's stated budget is
    below break-even, and the tool call that mints the link must charge the
    FLOOR, never the requested amount -- regardless of what the model's own
    reply text claims."""
    captured = {}

    async def fake_create_link(self, **kwargs):
        captured.update(kwargs)
        return {"checkout_url": "https://buy.stripe.com/test_123", "payment_id": "pay_1"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)
    config = _config()
    conv = _conv(crm_client_id="client-1", client_name="Ahmed", client_phone="+971501234567")
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    # Isolates the break-even floor from `_verified_charge_amount`'s
    # separate standing-price repair (which would otherwise raise a
    # below-standing-price request all the way to `lowest_offered_price`
    # before this clamp ever sees it) -- set the standing price to the
    # requested amount itself so only the floor clamp under test fires.
    conv.lowest_offered_price = 300.0

    result = await full_script_tools.execute_payment_link(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 300.0, "payment_method": "stripe"},
    )

    assert result["clamped_to_break_even"] is True
    assert result["net_amount"] == 550.0
    assert captured["amount"] == 550.0  # the ACTUAL minted amount, never the requested 300
    assert conv.payment_link_amount == 550.0
    assert conv.negotiated_price == 550.0
    # A live transcript showed the model mint at the (correct) clamped
    # amount but then DESCRIBE the client's original requested amount in its
    # reply text -- this note is what steers it to state the real number.
    assert "550" in result["note"]


async def test_payment_link_at_or_above_floor_is_unclamped(monkeypatch):
    async def fake_create_link(self, **kwargs):
        return {"checkout_url": "https://buy.stripe.com/test_456", "payment_id": "pay_2"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    # See the sibling floor test above -- isolates this clamp from
    # `_verified_charge_amount`'s separate standing-price repair.
    conv.lowest_offered_price = 700.0

    result = await full_script_tools.execute_payment_link(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 700.0, "payment_method": "stripe"},
    )

    assert result["clamped_to_break_even"] is False
    assert result["net_amount"] == 700.0
    assert "note" not in result


# ─── _walk_away_budget_floor -- Engine Room's 2026-08-07 walk-away rule ──


def test_walk_away_floor_requires_all_four_conditions():
    """Missing any ONE of the conditions (budget on file, budget genuinely
    below break-even, break-even already reached, a current-turn refusal)
    must leave the ordinary break-even floor untouched."""
    base = dict(client_stated_budget=500.0, lowest_offered_price=700.0, client_walk_away_signal=True)

    # Missing budget.
    conv = _conv(**{**base, "client_stated_budget": None})
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 700.0

    # Break-even not actually reached yet (still above it).
    conv = _conv(**{**base, "lowest_offered_price": 900.0})
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 700.0

    # Neither refusal signal set this turn -- the client is not pushing back.
    conv = _conv(**{**base, "client_walk_away_signal": False})
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 700.0

    # Budget is not actually below break-even -- nothing to except.
    conv = _conv(**{**base, "client_stated_budget": 800.0})
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 700.0

    # No break-even configured at all.
    conv = _conv(**base)
    assert full_script_tools._walk_away_budget_floor(conv, None) is None


def test_walk_away_floor_relaxes_to_the_stated_budget_when_all_conditions_hold():
    conv = _conv(client_stated_budget=500.0, lowest_offered_price=700.0, client_walk_away_signal=True)
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 500.0


def test_plain_refusal_without_leaving_words_opens_the_exception():
    """A refusal is a refusal however it is worded. The live transcript
    this closes refused four times -- "sorry i can not", "ok then we can
    not have a deal", "if i give you 500 ?" -- and matched `_WALK_AWAY_RE`
    on none of them, so the floor never relaxed and the bot held at
    break-even until the client left. `client_refused_this_turn` is the
    broad signal; walk-away wording is now just one way to set it."""
    conv = _conv(
        client_stated_budget=500.0,
        lowest_offered_price=700.0,
        client_walk_away_signal=False,
        client_refused_this_turn=True,
    )
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 500.0


def test_a_budget_at_or_above_the_floor_is_simply_accepted():
    """Live transcript, ladder [6000, 5400, 4900, 4165, 3800], floor 3800:
    standing at 4900 the client offered 4000 -- 200 ABOVE the floor -- and
    the bot descended the ladder anyway and quoted 3800 as its "final
    offer", talking the client down from their own number. A budget at or
    above the floor is good business: take it."""
    quote = {"break_even_cost": 3800.0, "opening_price": 6000.0, "currency": "AED"}
    conv = _conv(
        client_stated_budget=4000.0, lowest_offered_price=4900.0,
        client_refused_this_turn=True, last_quoted_price=quote,
    )
    assert full_script_tools.acceptable_budget_amount(conv, 3800.0) == 4000.0
    # It is NOT the below-floor exception, and must not relax the floor.
    assert full_script_tools.budget_rescue_amount(conv, 3800.0) is None
    assert full_script_tools._walk_away_budget_floor(conv, 3800.0) == 3800.0

    # Never charge MORE than the standing offer, whatever they name.
    conv = _conv(
        client_stated_budget=8000.0, lowest_offered_price=4900.0,
        client_refused_this_turn=True, last_quoted_price=quote,
    )
    assert full_script_tools.acceptable_budget_amount(conv, 3800.0) == 4900.0

    # Below the floor is the rescue's business, not this rule's.
    conv = _conv(
        client_stated_budget=3000.0, lowest_offered_price=4900.0,
        client_refused_this_turn=True, last_quoted_price=quote,
    )
    assert full_script_tools.acceptable_budget_amount(conv, 3800.0) is None

    # Already agreed -- the ordinary payment path owns the turn.
    conv = _conv(
        client_stated_budget=4000.0, lowest_offered_price=4900.0, last_quoted_price=quote,
    )
    assert full_script_tools.acceptable_budget_amount(conv, 3800.0) is None


_LADDER_QUOTE = {
    "break_even_cost": 3800.0, "opening_price": 6000.0, "currency": "AED",
    "price_ladder": [6000.0, 5400.0, 4900.0, 4165.0, 3800.0],
}


def test_the_clients_own_figure_quoted_back_is_not_an_offer_the_bot_made():
    """`track_lowest_stated_price` scans the bot's reply for prices and
    ratchets `lowest_offered_price` down to the lowest one. It counted the
    CLIENT's budget, quoted back while being refused, as the bot's own
    offer. Live: client said "i can only pay 600", the reply said "While I
    can't match AED 600 just yet, I can bring this down to AED 800" -- a
    refusal of 600 and an offer of 800 -- and the standing price dropped to
    600. The next round's rung was then computed from 600
    (`standing=600.0 using_ladder_rung=560.0`, logged) and the bot offered
    AED 560 to a client who had just said they would pay 600."""
    ladder = [900.0, 810.0, 800.0, 700.0, 630.0, 560.0, 550.0]
    quote = {"break_even_cost": 550.0, "opening_price": 900.0,
             "currency": "AED", "price_ladder": ladder}

    conv = _conv(lowest_offered_price=810.0, client_stated_budget=600.0,
                 last_quoted_price=quote)
    full_script_tools.track_lowest_stated_price(
        conv, "While I can't match AED 600 just yet, I can bring this down to AED 800.")
    assert conv.lowest_offered_price == 800.0

    # A genuine offer is still tracked.
    conv2 = _conv(lowest_offered_price=900.0, client_stated_budget=600.0,
                  last_quoted_price=quote)
    full_script_tools.track_lowest_stated_price(conv2, "I can bring this down to AED 810.")
    assert conv2.lowest_offered_price == 810.0

    # Belt-and-braces: a rung can never fall below an acceptable budget,
    # however the standing price got there.
    drifted = _conv(lowest_offered_price=600.0, client_stated_budget=600.0,
                    client_refused_this_turn=True, last_quoted_price=quote)
    budget_floor = full_script_tools.acceptable_budget_amount(drifted, 550.0)
    assert budget_floor == 600.0
    assert full_script_tools.next_ladder_rung(ladder, 600.0, floor=budget_floor) == 600.0
    assert full_script_tools.next_ladder_rung(ladder, 600.0) == 560.0  # the old result


def test_a_budget_does_not_end_the_ladder_while_rungs_remain_above_it():
    """A budget sets a floor under the negotiation, it does not end it.
    While the next rung is still ABOVE the client's number it must be
    offered -- they may settle higher than they first asked. Live: on the
    ladder [6000, 5400, 4900, 4165, 3800] a client who said 4,000 right
    after the opening quote was taken at 4,000 on the spot, and the three
    rungs above their own number were never offered at all."""
    def at(standing):
        conv = _conv(
            client_stated_budget=4000.0, lowest_offered_price=standing,
            client_refused_this_turn=True, last_quoted_price=_LADDER_QUOTE,
        )
        return full_script_tools.acceptable_budget_amount(conv, 3800.0)

    # Rungs still above 4,000 -- keep negotiating.
    assert at(6000.0) is None   # next 5400
    assert at(5400.0) is None   # next 4900
    assert at(4900.0) is None   # next 4165
    # Next rung would be 3,800, at/below their figure -- accept theirs.
    assert at(4165.0) == 4000.0


def test_a_below_floor_budget_never_short_circuits_the_ladder():
    """Every rung is above it, so the ladder simply runs to the floor and
    the below-floor last-resort rule takes over there -- the two rules meet
    at break-even with no gap and no overlap."""
    for standing in (6000.0, 5400.0, 4900.0, 4165.0, 3800.0):
        conv = _conv(
            client_stated_budget=200.0, lowest_offered_price=standing,
            client_refused_this_turn=True, last_quoted_price=_LADDER_QUOTE,
        )
        assert full_script_tools.acceptable_budget_amount(conv, 3800.0) is None

    conv = _conv(
        client_stated_budget=200.0, lowest_offered_price=3800.0,
        client_refused_this_turn=True, last_quoted_price=_LADDER_QUOTE,
    )
    assert full_script_tools.budget_rescue_amount(conv, 3800.0) == 200.0


def test_an_accepted_price_survives_the_ladder_snap():
    """`repair_price_to_ladder` snaps off-ladder figures to the nearest
    rung, to stop the model INVENTING prices. An accepted client budget is
    the opposite of invented. Live: the client agreed at AED 4,000 (stored
    correctly -- total_amount 4000.0, schedule 4 x 1,000) and the reply's
    total was rewritten to "AED 3,800.00", so they were shown four 1,000s
    under a stated total of 3,800 -- and `track_lowest_stated_price` then
    read that 3,800 back as the bot's own new standing offer."""
    text = "the chapter-wise instalment plan for a total of AED 4,000.00"
    accepted = _conv(
        client_stated_budget=4000.0, lowest_offered_price=4165.0,
        client_refused_this_turn=True, last_quoted_price=_LADDER_QUOTE,
        full_script_pending_instalment_params={"total_amount": 4000.0},
    )
    assert full_script_tools.repair_price_to_ladder(accepted, text) == text

    # An invented figure nobody named is still snapped down to a rung.
    assert "AED 4,165.00" in full_script_tools.repair_price_to_ladder(
        accepted, "I can do AED 4,300.00 for you.")

    # The client's own figure is never rewritten, even mid-ladder where
    # ACCEPTING it is not authorised yet: this guard cannot tell "your
    # budget of AED 4,000" from an offer of 4,000, and altering a number
    # the client themselves said is wrong under either reading. Live: the
    # client offered 4,000 and the reply opened "Thank you for sharing your
    # budget of AED 3,800.00" -- a figure they never mentioned. Premature
    # acceptance is blocked where it costs money instead (see
    # `test_a_budget_does_not_end_the_ladder_while_rungs_remain_above_it`
    # and `_verified_charge_amount`).
    mid = _conv(
        client_stated_budget=4000.0, lowest_offered_price=5400.0,
        client_refused_this_turn=True, last_quoted_price=_LADDER_QUOTE,
    )
    assert full_script_tools.repair_price_to_ladder(
        mid, "your budget of AED 4,000.00") == "your budget of AED 4,000.00"


def test_a_gross_total_is_not_snapped_onto_the_ladder():
    """`repair_price_to_ladder`'s docstring assumed a gross total is
    structurally excluded by sitting ABOVE the opening price. That only
    holds while the discount is smaller than VAT+fee. Live, ladder [900,
    810, 800, 700, 630, 560, 550] with 5% VAT + 4% fee: the model correctly
    wrote the 810 rung's gross of 882.90, which sits inside the band and on
    no rung, and the guard snapped it back to 810 -- so the reply itemised
    "AED 40.50 VAT" and "AED 32.40 fee" and then announced a total of AED
    810.00, the figure before either was added."""
    quote = {
        "break_even_cost": 550.0, "opening_price": 900.0, "currency": "AED",
        "price_ladder": [900.0, 810.0, 800.0, 700.0, 630.0, 560.0, 550.0],
        "opening_total": {"vat_percentage": 5.0, "transaction_fee_percentage": 4.0},
    }
    conv = _conv(lowest_offered_price=810.0, last_quoted_price=quote)
    text = ("the price is AED 810.00. After 5% VAT (AED 40.50) and a 4% "
            "transaction fee (AED 32.40), the total comes to AED 882.90.")
    assert full_script_tools.repair_price_to_ladder(conv, text) == text

    # Every rung's gross is exempt, not just the current one.
    for rung in quote["price_ladder"]:
        gross = f"total AED {round(rung * 1.09, 2):,.2f}"
        assert full_script_tools.repair_price_to_ladder(conv, gross) == gross

    # A figure that is neither a rung nor any rung's gross is still snapped.
    assert full_script_tools.repair_price_to_ladder(
        conv, "I can do AED 833.00") == "I can do AED 810.00"


def test_only_a_fabricated_payment_link_destroys_a_reply():
    """`redact_fabricated_payment_link` replaces the WHOLE reply with a
    stall line, so what counts as "fabricated" has to be narrow. It used to
    treat every URL that wasn't the stored payment link as one -- and the
    moment the script gained a trust-objection answer carrying the company
    website, every such reply was wiped, the post-redaction stall retry
    fired, and the conversation jammed on "One moment - let me get that
    payment link ready for you." for every message after it."""
    stall = "One moment — let me get that payment link ready for you."
    real = "http://localhost:8000/api/v1/engine-room/payments/abc-123/open"

    plain = _conv()
    website = ("We have been doing this for years — 99% Client Satisfaction. "
               "See for yourself at https://egeeksglobal.com/ .")
    assert full_script_tools.redact_fabricated_payment_link(plain, website) == website

    # Payment-shaped, or any unknown link offered while talking about
    # paying, is still destroyed.
    for text in (
        "Here is your payment link: https://example.com/whatever",
        "You can pay here: https://egeeksglobal.com/checkout/9912",
        "Complete your payment at https://pay.example.com/abc",
    ):
        assert full_script_tools.redact_fabricated_payment_link(plain, text) == stall

    # The real stored link passes.
    issued = _conv(payment_link=real)
    good = f"Here is your secure payment link: {real}"
    assert full_script_tools.redact_fabricated_payment_link(issued, good) == good
    # A DIFFERENT payment URL, with a real link on file, is CORRECTED rather
    # than destroying the reply: it is almost always the previous link for
    # this same conversation (the model repeating one it remembers after a
    # re-negotiation minted a new one), and the stored link is the only
    # valid one there is. Deleting the reply instead turned a normal
    # "here is your updated link" turn into the stall line, which the retry
    # loop then repeated to every following message.
    corrected = full_script_tools.redact_fabricated_payment_link(
        issued, "Here is your payment link: https://evil.example.com/pay/1")
    assert real in corrected and "evil.example.com" not in corrected
    # ...and an ordinary website is fine even once a link exists.
    aside = "Meanwhile you can read about us at https://egeeksglobal.com/"
    assert full_script_tools.redact_fabricated_payment_link(issued, aside) == aside


def test_an_itemised_total_must_equal_the_sum_of_its_own_parts():
    """Live: "the price ... is AED 810. After adding 5% VAT (AED 40.50) and
    a 4% transaction fee (AED 32.40), the total comes to AED 810.00." The
    components are right; the total is the figure from before either was
    added, quoting the client 72.90 under what checkout will charge.

    The arithmetic comes from the message's own numbers, so it is
    self-contained: each component implies a net, and when the two agree
    there is exactly one total the sentence can mean."""
    quote = {
        "break_even_cost": 550.0, "opening_price": 900.0, "currency": "AED",
        "price_ladder": [900.0, 810.0, 800.0, 700.0, 630.0, 560.0, 550.0],
        "opening_total": {"vat_percentage": 5.0, "transaction_fee_percentage": 4.0},
    }
    conv = _conv(lowest_offered_price=810.0, last_quoted_price=quote)

    live = ("the price is AED 810. After adding 5% VAT (AED 40.50) and a 4% "
            "transaction fee (AED 32.40), the total comes to AED 810.00.")
    out = full_script_tools.repair_stated_total(conv, live)
    assert "882.90" in out
    # Only the TOTAL is rewritten -- the net appears earlier as the same
    # figure, so a value-based replacement would have corrected the price
    # and left the total wrong.
    assert "AED 810." in out and "40.50" in out and "32.40" in out
    # ...and the ladder guard does not snap the corrected gross away again.
    assert "882.90" in full_script_tools.repair_price_to_ladder(conv, out)

    # A correct total is byte-identical.
    good = ("AED 810.00, with 5% VAT (AED 40.50) and a 4% transaction fee "
            "(AED 32.40), the total comes to AED 882.90.")
    assert full_script_tools.repair_stated_total(conv, good) == good

    # Nothing to check, or components that imply different nets -> untouched.
    for text in (
        "the price is AED 810.00. Shall I proceed?",
        "the total comes to AED 882.90.",
        "Instalment 1: AED 660 on 11 August 2026.",
        "VAT (AED 40.50) and a transaction fee (AED 99.00), total AED 810.00.",
    ):
        assert full_script_tools.repair_stated_total(conv, text) == text


def test_a_skipped_ladder_rung_is_repaired_up_to_the_rung_that_is_due():
    """Ladder MEMBERSHIP is not enough -- the figure has to be the rung the
    negotiation has actually reached. Live: standing at AED 6,000, the
    system computed and handed the model the correct next rung
    (`using_ladder_rung=5400.0`, logged), and the reply announced "a 10%
    loyalty discount ... brings the price down to AED 4,900" -- two rungs
    down, and not 10% off anything. Every guard passed it because 4,900 is
    a valid entry in this ladder. Raising a not-yet-sent figure is not an
    offer increase: the client has not seen it."""
    conv = _conv(lowest_offered_price=6000.0, last_quoted_price=_LADDER_QUOTE)
    out = full_script_tools.repair_price_to_ladder(
        conv, "a 10% loyalty discount brings the price down to AED 4,900.00")
    assert "AED 5,400.00" in out and "4,900" not in out

    # The rung that IS due passes through untouched.
    assert full_script_tools.repair_price_to_ladder(
        conv, "down to AED 5,400.00") == "down to AED 5,400.00"
    # As does a figure above it (restating the opening quote).
    assert full_script_tools.repair_price_to_ladder(
        conv, "AED 6,000.00") == "AED 6,000.00"

    # Once 5,400 has been offered, 4,900 is the rung that is due.
    stepped = _conv(lowest_offered_price=5400.0, last_quoted_price=_LADDER_QUOTE)
    assert full_script_tools.repair_price_to_ladder(
        stepped, "AED 4,900.00") == "AED 4,900.00"
    assert "AED 4,900.00" in full_script_tools.repair_price_to_ladder(
        stepped, "AED 4,165.00")


def test_an_accepted_below_floor_price_becomes_the_floor_for_display_too():
    """`repair_offer_out_of_bounds` read `break_even_cost` raw, so once a
    below-floor concession had been accepted AND invoiced it kept rewriting
    later mentions back UP to break-even -- an offer increase, on a price
    the client had already been billed for.

    Live: rescued at AED 3,300 against a 3,800 break-even, link minted. The
    log line says it all -- `floor=3800.0 ceiling=3300.0`: a floor above the
    ceiling is a contradiction, not a band, and resolving it towards the
    floor produced exactly the increase the ceiling forbids. The client was
    told 3,800 repeatedly after being invoiced 3,300."""
    quote = {"break_even_cost": 3800.0, "opening_price": 6000.0, "currency": "AED"}
    conv = _conv(
        last_quoted_price=quote, accepted_below_floor_price=3300.0,
        lowest_offered_price=3300.0, client_stated_budget=3300.0,
    )
    out = full_script_tools.repair_offer_out_of_bounds(
        conv, "Let me confirm AED 3,100.00 and proceed.")
    assert "AED 3,300.00" in out and "3,800" not in out
    # The agreed figure itself is left alone.
    assert full_script_tools.repair_offer_out_of_bounds(
        conv, "Let me confirm AED 3,300.00 and proceed."
    ) == "Let me confirm AED 3,300.00 and proceed."
    # And an increase above it is still clamped back down.
    assert "AED 3,300.00" in full_script_tools.repair_offer_out_of_bounds(
        conv, "Let me confirm AED 3,900.00 and proceed.")

    # With no concession accepted, break-even is still the floor.
    plain = _conv(last_quoted_price=quote, lowest_offered_price=3800.0)
    repaired = full_script_tools.repair_offer_out_of_bounds(
        plain, "Let me confirm AED 200.00 and proceed.")
    # `_rewrite_offer_in_text` copies the source's comma style.
    assert "3800.00" in repaired.replace(",", "")


def test_the_due_rung_survives_advance_negotiations_own_ratchet():
    """`execute_advance_negotiation` calls `_note_offered_price` the moment
    it runs -- BEFORE the model has written anything -- so the standing
    price has already moved to the resolved rung by the time the outgoing
    text is checked. Re-deriving the due rung from it therefore measures
    against a price the client was never told, and waves through the very
    skip this guard exists to catch.

    Exact live sequence: standing AED 6,000, the tool resolved 5,400
    (`using_ladder_rung=5400.0`, logged) and ratcheted to it; the reply then
    said "I can offer a revised rate at AED 4,900" and passed every guard,
    because against a standing 5,400 that IS the next rung. The 5,400 rung
    was consumed by the state and never spoken."""
    conv = _conv(
        lowest_offered_price=5400.0, full_script_due_rung=5400.0,
        last_quoted_price=_LADDER_QUOTE,
    )
    out = full_script_tools.repair_price_to_ladder(
        conv, "I can offer a revised rate at AED 4,900.00")
    assert "AED 5,400.00" in out and "4,900" not in out
    # The figure the tool actually resolved passes through.
    assert full_script_tools.repair_price_to_ladder(
        conv, "AED 5,400.00") == "AED 5,400.00"

    # Per-turn: cleared at the top of each turn, so it never holds a later
    # reply to a rung resolved several turns ago.
    later = _conv(
        lowest_offered_price=4900.0, full_script_due_rung=None,
        last_quoted_price=_LADDER_QUOTE,
    )
    assert full_script_tools.repair_price_to_ladder(
        later, "AED 4,165.00") == "AED 4,165.00"


def test_an_accepted_budget_is_not_repaired_back_up_to_the_standing_price():
    """`_verified_charge_amount` repairs anything below the standing price
    UP to it, which would silently undo the acceptance at the charge: the
    client is told "AED 4,000, here is your link" and billed 4,900."""
    quote = {"break_even_cost": 3800.0, "opening_price": 6000.0, "currency": "AED"}
    conv = _conv(
        client_stated_budget=4000.0, lowest_offered_price=4900.0,
        client_refused_this_turn=True, last_quoted_price=quote,
    )
    floor = full_script_tools.acceptable_budget_amount(conv, 3800.0)
    assert full_script_tools._verified_charge_amount(
        conv, 4000.0, tag="t", minimum_floor=floor) == 4000.0
    # Without it, the old behaviour -- the bug this guards.
    assert full_script_tools._verified_charge_amount(conv, 4000.0, tag="t") == 4900.0
    # A fabricated number is still repaired up to the accepted figure.
    assert full_script_tools._verified_charge_amount(
        conv, 0.0, tag="t", minimum_floor=floor) == 4000.0


def test_budget_rescue_amount_agrees_with_the_floor_it_authorises():
    """The engine tells the model the exception is open using
    `budget_rescue_amount`; the payment tools enforce it using
    `_walk_away_budget_floor`. Telling the model to accept a figure the
    tool would then clamp back up is the failure mode this pairing exists
    to prevent, so the two must never disagree."""
    conv = _conv(
        client_stated_budget=500.0, lowest_offered_price=700.0, client_refused_this_turn=True
    )
    assert full_script_tools.budget_rescue_amount(conv, 700.0) == 500.0
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 500.0

    # Client agreed this turn -- nothing to rescue, ordinary floor stands.
    conv = _conv(client_stated_budget=500.0, lowest_offered_price=700.0)
    assert full_script_tools.budget_rescue_amount(conv, 700.0) is None
    assert full_script_tools._walk_away_budget_floor(conv, 700.0) == 700.0


async def test_payment_link_walk_away_exception_charges_the_stated_budget(monkeypatch):
    """The exact live incident: break-even (AED 700) had already been
    offered and refused multiple times, the client stated a budget of AED
    500 and then explicitly signalled walking away ("ok leave it, bye"),
    and the bot never produced a payment link for the agreed walk-away
    price -- it kept holding at 700 indefinitely. With all three
    conditions verified, `create_payment_link` must now honour the
    client's stated budget instead of the ordinary floor."""
    captured = {}

    async def fake_create_link(self, **kwargs):
        captured.update(kwargs)
        return {"checkout_url": "https://buy.stripe.com/test_walkaway", "payment_id": "pay_wa"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)
    config = _config()
    conv = _conv(crm_client_id="client-1", client_name="Moiz", client_phone="+971501234567")
    conv.last_quoted_price = {"opening_price": 1200.0, "break_even_cost": 700.0}
    conv.lowest_offered_price = 700.0  # break-even already offered
    conv.client_stated_budget = 500.0
    conv.client_walk_away_signal = True

    result = await full_script_tools.execute_payment_link(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 500.0, "payment_method": "stripe"},
    )

    assert result["clamped_to_break_even"] is False
    assert result["net_amount"] == 500.0
    assert captured["amount"] == 500.0
    assert conv.payment_link_amount == 500.0


async def test_payment_link_walk_away_signal_alone_does_not_bypass_the_floor(monkeypatch):
    """Regression guard: the walk-away signal on its own (no break-even
    offered yet) must NOT let an arbitrary low request through -- an
    ordinary below-floor request still gets clamped to break-even exactly
    as before."""
    async def fake_create_link(self, **kwargs):
        return {"checkout_url": "https://buy.stripe.com/test_x", "payment_id": "pay_x"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)
    config = _config()
    conv = _conv(crm_client_id="client-1", client_name="Moiz", client_phone="+971501234567")
    conv.last_quoted_price = {"opening_price": 1200.0, "break_even_cost": 700.0}
    conv.lowest_offered_price = 1200.0  # break-even NOT yet reached
    conv.client_stated_budget = 500.0
    conv.client_walk_away_signal = True

    result = await full_script_tools.execute_payment_link(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 500.0, "payment_method": "stripe"},
    )

    # Break-even was never actually reached (lowest_offered=1200 > 700), so
    # the walk-away exception does not apply -- `_verified_charge_amount`'s
    # ordinary standing-price protection catches the below-standing-price
    # request exactly as it would have before this fix existed, repairing
    # it up to the standing price (1200), not down to break-even (which
    # would only happen via the floor clamp, and 1200 already clears it).
    assert result["net_amount"] == 1200.0
    assert "note" in result


async def test_payment_link_redirects_to_instalment_confirm_when_a_plan_is_pending(monkeypatch):
    """Live bug: asked to finalise an instalment plan it had just shown the
    client ("AED 275 first instalment"), the model called create_payment_link
    instead of confirm_instalment_plan -- minting a link for the FULL
    negotiated price (~2x what the client had agreed to for "instalment 1").
    Since a pending preview means the client is confirming a specific
    schedule, a same-turn full-payment call must be treated as that
    confirmation, protecting the charge regardless of which tool name the
    model reached for."""
    captured = {}

    async def fake_calculate_instalment(self, **kwargs):
        return {
            "calculated_instalments": [
                {"instalment_number": 1, "amount": 275.0, "due_date": "2026-08-03"},
                {"instalment_number": 2, "amount": 275.0, "due_date": "2026-08-30"},
            ]
        }

    async def fake_create_instalment_plan(self, **kwargs):
        return {"id": "plan-1"}

    async def fake_create_link(self, **kwargs):
        captured.update(kwargs)
        return {"checkout_url": "https://buy.stripe.com/test_inst", "payment_id": "pay_inst"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "calculate_instalment_plan", fake_calculate_instalment)
    monkeypatch.setattr(CrmClient, "create_instalment_plan", fake_create_instalment_plan)
    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)

    config = _config()
    conv = _conv(confirmed_deadline_iso="2026-09-01")
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    # Client has already been shown a preview -- awaiting confirmation.
    await full_script_tools.execute_preview_instalment_plan(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 550.0, "order_type": "single_assignment", "plan_type": "split"},
    )
    assert conv.full_script_pending_instalment_params is not None

    # Model (wrongly) calls the FULL payment tool instead of
    # confirm_instalment_plan -- must still charge the instalment share.
    result = await full_script_tools.execute_payment_link(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 550.0, "payment_method": "stripe"},
    )

    assert captured["amount"] == 275.0  # half of 550, never the full 550
    assert result["amount"] == 275.0
    assert result["instalment_number"] == 1


# ─── clamp_to_lowest_offered / _note_offered_price -- "an offer never
# increases" ─────────────────────────────────────────────────────────────


def test_clamp_to_lowest_offered_caps_an_increase():
    amount, clamped = full_script_tools.clamp_to_lowest_offered(850.0, 600.0)
    assert (amount, clamped) == (600.0, True)


def test_clamp_to_lowest_offered_is_a_no_op_at_or_below_ceiling():
    assert full_script_tools.clamp_to_lowest_offered(600.0, 600.0) == (600.0, False)
    assert full_script_tools.clamp_to_lowest_offered(500.0, 600.0) == (500.0, False)


def test_clamp_to_lowest_offered_no_op_when_nothing_offered_yet():
    assert full_script_tools.clamp_to_lowest_offered(900.0, None) == (900.0, False)


def test_note_offered_price_only_ever_lowers():
    conv = _conv()
    full_script_tools._note_offered_price(conv, 900.0)
    assert conv.lowest_offered_price == 900.0
    full_script_tools._note_offered_price(conv, 950.0)  # higher -- ignored
    assert conv.lowest_offered_price == 900.0
    full_script_tools._note_offered_price(conv, 700.0)  # lower -- ratchets down
    assert conv.lowest_offered_price == 700.0


def test_note_offered_price_invalidates_a_stale_payment_link():
    """Engine Room's 2026-08-07 conclusive finding: two consecutive bot
    messages carried the byte-identical link URL while the stated price
    changed both times, and Engine Room's own records showed no second
    link was ever created -- the model reused the old URL and rewrote the
    prose around it instead of calling create_payment_link again. Closed
    BY CONSTRUCTION: once the negotiated price genuinely moves past an
    already-issued link's own amount, that link (and its VAT/fee/gross
    breakdown) is cleared outright, so there is nothing left to reuse."""
    conv = _conv()
    conv.payment_link = "https://buy.stripe.com/test_abc"
    conv.payment_link_amount = 700.0
    conv.gross_amount = 763.0
    conv.vat_amount = 35.0
    conv.transaction_fee_amount = 28.0

    full_script_tools._note_offered_price(conv, 550.0)  # price moved down

    assert conv.payment_link is None
    assert conv.payment_link_amount is None
    assert conv.gross_amount is None
    assert conv.vat_amount is None
    assert conv.transaction_fee_amount is None
    assert conv.lowest_offered_price == 550.0


def test_note_offered_price_leaves_a_still_accurate_link_alone():
    """A repeated note for the SAME amount the link was already issued
    for is not staleness -- must not be cleared."""
    conv = _conv()
    conv.payment_link = "https://buy.stripe.com/test_abc"
    conv.payment_link_amount = 700.0
    conv.gross_amount = 763.0

    full_script_tools._note_offered_price(conv, 700.0)

    assert conv.payment_link == "https://buy.stripe.com/test_abc"
    assert conv.payment_link_amount == 700.0


def test_note_offered_price_no_op_when_no_link_is_on_file():
    conv = _conv()
    full_script_tools._note_offered_price(conv, 550.0)
    assert conv.payment_link is None
    assert conv.lowest_offered_price == 550.0


async def test_payment_link_caps_amount_that_increased_after_a_lower_offer(monkeypatch):
    """Live bug: after correctly holding at break-even (AED 600) on a
    below-floor budget, further client pushback made the model invent a
    NEW, HIGHER number (AED 850) instead of re-asserting 600 -- the client
    was then charged MORE after pushing back. The actual mint must never
    exceed a number already offered, regardless of what the model asks
    for."""
    captured = {}

    async def fake_create_link(self, **kwargs):
        captured.update(kwargs)
        return {"checkout_url": "https://buy.stripe.com/test_789", "payment_id": "pay_3"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 600.0  # already held at break-even earlier

    result = await full_script_tools.execute_payment_link(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 850.0, "payment_method": "stripe"},
    )

    assert result["clamped_to_lowest_offered"] is True
    assert result["net_amount"] == 600.0
    assert captured["amount"] == 600.0  # the ACTUAL minted amount, never 850
    assert conv.payment_link_amount == 600.0
    assert "600" in result["note"]


async def test_new_quote_for_different_task_resets_the_offer_ceiling(monkeypatch):
    """A genuinely new/different quote (different pricing_rule_id) is a new
    negotiation -- a higher starting price than a PREVIOUS task's floor is
    legitimate, so the ceiling resets to the new quote's own opening price."""
    async def fake_calculate(self, **kwargs):
        return {"pricing_rule_id": "rule-2", "opening_price": 2000.0, "break_even_cost": 1200.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()
    conv.last_quoted_price = {"pricing_rule_id": "rule-1", "opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 600.0  # left over from the previous (different) task

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Dissertation"}
    )

    assert conv.lowest_offered_price == 2000.0


async def test_same_quote_reuse_does_not_reset_the_offer_ceiling(monkeypatch):
    """Re-calling the pricing tool for the SAME already-quoted task (same
    pricing_rule_id) must not undo downward negotiation progress."""
    async def fake_calculate(self, **kwargs):
        return {"pricing_rule_id": "rule-1", "opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()
    conv.last_quoted_price = {"pricing_rule_id": "rule-1", "opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 600.0  # already negotiated down

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert conv.lowest_offered_price == 600.0  # unchanged, not reset to 900


async def test_pricing_lookup_after_a_confirmed_order_starts_a_new_order_cycle(monkeypatch):
    """Live bug: a client whose first order is paid asks for a second one.
    The second order's payment came back reporting the FIRST order's Order
    ID (and no second CRM order was ever created), because
    `payment_confirmed_at`/`order_id`/`payment_id` from order 1 were never
    cleared -- `execute_check_payment_status`'s `already_confirmed`
    short-circuit can't tell the two orders apart. A pricing lookup run
    while a PRIOR order is already confirmed can only be for a NEW order, so
    it must reset the settled-order identity fields and the negotiation/
    payment-link state -- even when (as here) the second task happens to
    hit the SAME catalogue row as the first."""
    async def fake_calculate(self, **kwargs):
        return {"pricing_rule_id": "rule-1", "opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()
    conv.last_quoted_price = {"pricing_rule_id": "rule-1", "opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 600.0
    conv.negotiated_price = 600.0
    conv.payment_confirmed_at = datetime.now(timezone.utc)
    conv.payment_id = "pay-order-1"
    conv.order_id = "order-1"
    conv.confirmed_order_snapshot = {"order_id": "order-1"}
    conv.payment_link = "https://pay.example/order-1"
    conv.payment_link_amount = 900.0
    conv.payment_method = "stripe"
    conv.payment_plan = "full"
    conv.full_script_pending_instalment_params = {"stale": "params"}

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert conv.payment_confirmed_at is None
    assert conv.payment_id is None
    assert conv.order_id is None
    assert conv.confirmed_order_snapshot is None
    assert conv.payment_link is None
    assert conv.payment_link_amount is None
    assert conv.negotiated_price is None
    assert conv.full_script_pending_instalment_params is None
    # The new order's ceiling is seeded fresh from ITS OWN opening price, not
    # left at the previous order's already-negotiated 600.
    assert conv.lowest_offered_price == 900.0


async def test_pricing_lookup_after_a_confirmed_order_clears_stale_task_and_deadline(monkeypatch):
    """Live bug, verified directly against the real backend: a THIRD order
    (Social Media Marketing Assignment, stated deadline 20 Sep 2026) was
    invoiced in the CRM as "Business Management Assignment" due 10 Sep
    2026 -- the SECOND, already-paid order's task and deadline -- because
    the new-order-cycle reset used to leave `pending_order_task`/
    `confirmed_deadline*` alone, so `execute_pricing_lookup`'s own "only
    capture if empty" task guard never got a chance to fire for the new
    task. The stale task/deadline must be cleared by the reset so the new
    task name is captured fresh and a real deadline is required again
    before the next quote."""
    async def fake_calculate(self, **kwargs):
        return {"pricing_rule_id": "rule-2", "opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv(pending_order_task="Business Management Assignment")
    conv.payment_confirmed_at = datetime.now(timezone.utc)
    conv.order_id = "order-2"

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Social Media Marketing Assignment"}
    )

    assert conv.pending_order_task == "Social Media Marketing Assignment"
    assert conv.confirmed_deadline is None
    assert conv.confirmed_deadline_iso is None


async def test_pricing_lookup_with_no_prior_confirmed_order_is_unaffected(monkeypatch):
    """The new-order-cycle reset must be a no-op on an ordinary first quote,
    or a mid-negotiation re-lookup, where nothing has been paid yet."""
    async def fake_calculate(self, **kwargs):
        return {"pricing_rule_id": "rule-1", "opening_price": 900.0, "break_even_cost": 550.0}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    config = _config()
    conv = _priced_conv()
    conv.payment_method = "stripe"
    conv.payment_plan = "full"

    await full_script_tools.execute_pricing_lookup(
        customer_config=config, conversation=conv, arguments={"task_name": "Marketing Assignment"}
    )

    assert conv.payment_confirmed_at is None
    assert conv.payment_method == "stripe"
    assert conv.payment_plan == "full"


# ─── repair_price_to_ladder / ladder_price_for_round -- "only
# table-derived figures may ever be quoted", enforced not requested ──────

LADDER = [1500.0, 1350.0, 1200.0, 1080.0, 960.0, 900.0]


def _ladder_conv():
    conv = _conv()
    conv.last_quoted_price = {
        "opening_price": 1500.0, "break_even_cost": 900.0,
        "currency": "AED", "price_ladder": list(LADDER),
    }
    return conv


def test_next_ladder_rung_steps_down_one_per_offered_price():
    assert full_script_tools.next_ladder_rung(LADDER, None) == 1500.0
    assert full_script_tools.next_ladder_rung(LADDER, 1500.0) == 1350.0
    assert full_script_tools.next_ladder_rung(LADDER, 1350.0) == 1200.0
    assert full_script_tools.next_ladder_rung(LADDER, 960.0) == 900.0
    # At (or below) the floor, holds there rather than running off the end.
    assert full_script_tools.next_ladder_rung(LADDER, 900.0) == 900.0
    assert full_script_tools.next_ladder_rung(LADDER, 500.0) == 900.0


def test_next_ladder_rung_does_not_consume_a_rung_without_a_price():
    """A live ladder walk skipped 1350 and 1200 outright because the rung
    was keyed on the objection ROUND, while the script's stage 2 (a
    value/USP reply) and stage 3 (payment plan) legitimately consume a
    round without quoting anything. Keyed on the standing price instead,
    those rounds leave the next rung untouched."""
    standing = 1500.0
    # Two non-price rounds in a row -- the standing price never moves...
    assert full_script_tools.next_ladder_rung(LADDER, standing) == 1350.0
    assert full_script_tools.next_ladder_rung(LADDER, standing) == 1350.0
    # ...and only an actually-offered price advances it.
    assert full_script_tools.next_ladder_rung(LADDER, 1350.0) == 1200.0


def test_repair_price_to_ladder_snaps_the_live_invented_figures():
    """The exact figures a live ladder walk produced -- 1250/1100/990
    against this ladder -- none of which is a real rung."""
    conv = _ladder_conv()
    for stated, expected in ((1250.0, "1,200.00"), (1100.0, "1,080.00"), (990.0, "960.00")):
        text = f"I can offer a revised rate at AED {stated:,.0f} for you."
        result = full_script_tools.repair_price_to_ladder(conv, text)
        assert expected in result, f"{stated} should snap to {expected}, got {result!r}"


def test_repair_price_to_ladder_leaves_real_rungs_untouched():
    conv = _ladder_conv()
    for rung in LADDER:
        text = f"The price is AED {rung:,.2f}. Shall I proceed?"
        assert full_script_tools.repair_price_to_ladder(conv, text) == text


def test_repair_price_to_ladder_ignores_out_of_band_numbers():
    """Gross totals (above opening), VAT/fee components (below floor) and
    non-price numbers are structurally out of the candidate band -- the
    same heuristic track_lowest_stated_price already relies on."""
    conv = _ladder_conv()
    text = (
        "The total is AED 1,635.00 including AED 75.00 VAT and AED 60.00 fees, "
        "for a 10 page assignment."
    )
    assert full_script_tools.repair_price_to_ladder(conv, text) == text


def test_repair_price_to_ladder_no_op_without_a_ladder():
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 1500.0, "break_even_cost": 900.0}
    text = "I can offer a revised rate at AED 1,250."
    assert full_script_tools.repair_price_to_ladder(conv, text) == text


def test_repair_price_to_ladder_snaps_down_never_up():
    """A figure between two rungs goes to the LOWER one -- the client has
    already been shown a number, and only honouring something lower can
    never become a bait-and-switch."""
    conv = _ladder_conv()
    result = full_script_tools.repair_price_to_ladder(conv, "How about AED 1,340?")
    assert "1,200.00" in result  # nearest rung at or below 1340


# ─── execute_advance_negotiation -- Engine Room owns the arithmetic ─────
# Their 2026-08-07 request, after the SAME script produced opposite
# outcomes on two runs the same afternoon: the model must ask Engine Room
# for the next rung instead of choosing one from the script's price table.


async def test_advance_negotiation_relays_the_backend_price(monkeypatch):
    captured = {}

    async def fake_advance(self, **kwargs):
        captured.update(kwargs)
        return {
            "next_stage": 6, "script_text": "Here is a better rate for you.",
            "current_price": 630.0, "is_at_break_even": False,
            "can_offer_instalment": False, "discount_applied": 10.0,
        }

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv(pending_order_task="Marketing Assignment", client_stated_budget=400.0)
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"}

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert result["price_to_offer"] == 630.0
    assert result["is_final"] is False
    assert result["suggested_message"] == "Here is a better rate for you."
    assert result["currency"] == "AED"
    # Not the floor -- the model must be told explicitly not to call it final.
    assert "note" in result
    # The client's already-stored budget is relayed without the model
    # having to re-supply it.
    assert captured["client_budget"] == 400.0
    # Backend stage and the offer ceiling both move with it.
    assert conv.negotiation_stage == 6
    assert conv.lowest_offered_price == 630.0


async def test_advance_negotiation_walks_the_ladder_when_backend_price_does_not_move(monkeypatch):
    """Verified directly against Engine Room's LIVE backend before this was
    wired up: `/negotiation/advance` advances the stage, the recommendation
    and `discount_applied` correctly, but returns `new_price` UNCHANGED at
    the opening price every single time (their stage-5 text literally read
    "This brings the price down to AED 1,200.00" against an opening price
    of 1,200). Relaying that verbatim would quote the opening price at
    every rung and never negotiate at all -- worse than the behaviour it
    replaced. The price therefore comes from Engine Room's OWN
    `price_ladder` instead, one rung down per objection."""
    async def fake_advance(self, **kwargs):
        return {  # the real backend's current (broken) shape
            "next_stage": 2, "current_price": 1200.0, "is_at_break_even": False,
            "script_text": "Let me apply a 10% loyalty discount. This brings the price down to AED 1,200.00.",
        }

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {
        "opening_price": 1200.0, "break_even_cost": 700.0, "currency": "AED",
        "price_ladder": [1200.0, 1080.0, 1050.0, 900.0, 810.0, 720.0, 700.0],
    }
    conv.lowest_offered_price = 1200.0  # opening quote already stated

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert result["price_to_offer"] == 1080.0  # one rung down, not 1200
    # The backend's own wording is kept, but its wrong embedded figure is
    # corrected to the price actually being offered.
    assert "1,080.00" in result["suggested_message"]
    assert "1,200.00" not in result["suggested_message"]

    # A second objection steps down again rather than repeating.
    result2 = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )
    assert result2["price_to_offer"] == 1050.0


async def test_advance_negotiation_prefers_the_backend_price_once_it_moves(monkeypatch):
    """Forward-compatibility guard: the ladder fallback exists only because
    the live backend's price is stuck. A returned price that IS a genuine
    step down is used directly, so no follow-up change is needed here when
    Engine Room fixes `new_price`."""
    async def fake_advance(self, **kwargs):
        return {"next_stage": 2, "current_price": 1080.0, "is_at_break_even": False}

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {
        "opening_price": 1200.0, "break_even_cost": 700.0,
        "price_ladder": [1200.0, 1080.0, 1050.0, 900.0, 810.0, 720.0, 700.0],
    }
    conv.lowest_offered_price = 1200.0

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )
    assert result["price_to_offer"] == 1080.0


async def test_advance_negotiation_holds_at_the_ladder_floor(monkeypatch):
    """Once the last rung is reached, further objections hold at the floor
    rather than running off the end of the ladder."""
    async def fake_advance(self, **kwargs):
        return {"next_stage": 12, "current_price": 1200.0, "is_at_break_even": True}

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {
        "opening_price": 1200.0, "break_even_cost": 700.0,
        "price_ladder": [1200.0, 1080.0, 1050.0, 900.0, 810.0, 720.0, 700.0],
    }
    conv.lowest_offered_price = 700.0  # already at the floor

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )
    assert result["price_to_offer"] == 700.0
    assert result["is_final"] is True


async def test_advance_negotiation_marks_the_floor_as_final(monkeypatch):
    """`is_final` is what gates finality wording -- Engine Room's "Only
    Break-Even may be called final" rule, enforced with their own
    determination rather than the model's judgement."""
    async def fake_advance(self, **kwargs):
        return {"next_stage": 10, "current_price": 550.0, "is_at_break_even": True}

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert result["price_to_offer"] == 550.0
    assert result["is_final"] is True
    assert "note" not in result


async def test_advance_negotiation_computes_is_final_when_backend_omits_it(monkeypatch):
    """An older/partial contract that doesn't send `is_at_break_even` must
    not silently default to "not final" -- it is computed against this
    quote's own floor instead."""
    async def fake_advance(self, **kwargs):
        return {"next_stage": 10, "current_price": 550.0}  # no is_at_break_even

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert result["is_final"] is True


async def test_advance_negotiation_clamps_a_below_floor_backend_price(monkeypatch):
    """Even an authoritative figure passes this module's own floor clamp --
    a contract change or upstream bug must never reach the client as a
    below-floor offer through this path."""
    async def fake_advance(self, **kwargs):
        return {"next_stage": 12, "current_price": 200.0, "is_at_break_even": False}

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert result["price_to_offer"] == 550.0


async def test_advance_negotiation_degrades_to_an_error_never_a_price(monkeypatch):
    """A negotiation-service outage must not produce a fabricated figure --
    it returns an explicit error so the model falls back to the Full
    Script's own ladder, with every other guardrail still in force."""
    async def failing(self, **kwargs):
        raise CrmClientError("unreachable", error_code="network_error")

    monkeypatch.setattr(CrmClient, "advance_negotiation", failing)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    result = await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert "error" in result
    assert "price_to_offer" not in result
    assert conv.lowest_offered_price is None


async def test_advance_negotiation_invalidates_a_stale_payment_link(monkeypatch):
    """The ladder moving past an already-issued link's amount is exactly
    the staleness `_note_offered_price` now clears -- Engine Room's item 1,
    reached through this new path too."""
    async def fake_advance(self, **kwargs):
        return {"next_stage": 6, "current_price": 630.0, "is_at_break_even": False}

    monkeypatch.setattr(CrmClient, "advance_negotiation", fake_advance)
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.payment_link = "https://buy.stripe.com/test_old"
    conv.payment_link_amount = 900.0
    conv.gross_amount = 981.0

    await full_script_tools.execute_advance_negotiation(
        customer_config=config, conversation=conv, arguments={},
    )

    assert conv.payment_link is None
    assert conv.payment_link_amount is None


# ─── execute_check_offer_amount -- catches a mid-negotiation increase
# BEFORE it's ever spoken, not just at payment-link mint time ────────────


async def test_check_offer_amount_caps_an_increase_and_ratchets_state():
    """Live bug: after correctly holding at break-even (600), further
    pushback made the model try to STATE a higher number (850) purely in
    text -- no tool call existed to catch this until (if) a payment link
    was minted. This tool gives every negotiation statement the same
    check-before-you-speak enforcement the pricing lookup already has."""
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 600.0  # already held at break-even

    result = await full_script_tools.execute_check_offer_amount(
        customer_config=config, conversation=conv, arguments={"amount": 850.0}
    )

    assert result == {"amount_to_state": 600.0, "was_capped": True}
    assert conv.lowest_offered_price == 600.0  # unchanged -- 600 was already the floor


async def test_check_offer_amount_allows_a_genuine_further_discount():
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 810.0

    result = await full_script_tools.execute_check_offer_amount(
        customer_config=config, conversation=conv, arguments={"amount": 700.0}
    )

    assert result == {"amount_to_state": 700.0, "was_capped": False}
    assert conv.lowest_offered_price == 700.0  # ratcheted down to the new, lower offer


async def test_check_offer_amount_still_enforces_break_even_floor():
    config = _config()
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 810.0

    result = await full_script_tools.execute_check_offer_amount(
        customer_config=config, conversation=conv, arguments={"amount": 400.0}
    )

    assert result == {"amount_to_state": 550.0, "was_capped": True}


async def test_check_offer_amount_rejects_non_numeric_input():
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_check_offer_amount(
        customer_config=config, conversation=conv, arguments={"amount": "not-a-number"}
    )

    assert "error" in result


# ─── track_lowest_stated_price -- passive safety net when the model skips
# check_offer_amount entirely (demonstrated live, repeatedly) ──────────────


def test_track_lowest_stated_price_catches_a_break_even_hold_statement():
    """Live bug: the model correctly said "the lowest we can offer is AED
    550" (break-even) but never called check_offer_amount, so nothing
    updated lowest_offered_price -- the NEXT turn then stated AED 750 with
    no ceiling to catch it against. This is the passive backstop."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 900.0

    full_script_tools.track_lowest_stated_price(
        conv, "Unfortunately AED 200 is below our break-even cost. The lowest we can offer is AED 550."
    )

    assert conv.lowest_offered_price == 550.0


def test_track_lowest_stated_price_ignores_out_of_range_numbers():
    """VAT/fee sub-amounts and unrelated numbers are typically far outside
    [break_even, opening_price] and must not corrupt the ceiling."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 900.0

    full_script_tools.track_lowest_stated_price(
        conv, "Your total is AED 963, which includes AED 45 VAT and AED 18 transaction fee."
    )

    # 45 and 18 are below break_even (550) and out of range -- ignored.
    # The only in-range number here would be a legitimate net figure, and
    # 963 is above opening_price (900) so it's also out of range -- no
    # candidate at all, ceiling stays unchanged.
    assert conv.lowest_offered_price == 900.0


def test_track_lowest_stated_price_never_raises_the_ceiling():
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 700.0

    full_script_tools.track_lowest_stated_price(conv, "I can offer AED 810 as a special discount.")

    assert conv.lowest_offered_price == 700.0  # 810 > 700 -- ignored, never raised


def test_track_lowest_stated_price_no_op_without_a_cached_quote():
    conv = _conv()
    full_script_tools.track_lowest_stated_price(conv, "Our office number is AED... just kidding, AED 500.")
    assert conv.lowest_offered_price is None


def test_track_lowest_stated_price_no_op_on_empty_text():
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    full_script_tools.track_lowest_stated_price(conv, "")
    assert conv.lowest_offered_price is None


# ─── repair_offer_out_of_bounds -- catches a stated price outside this
# quote's allowed bounds in EITHER direction: below break-even (the single
# most-repeated live failure this session) or above the established
# ceiling (observed after a client said goodbye and re-engaged). ──────────


def test_repair_offer_out_of_bounds_rewrites_below_floor_confirmation():
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    text = "Given your situation, I will do my best to accommodate. Let me confirm AED 200 and proceed."
    result = full_script_tools.repair_offer_out_of_bounds(conv, text)

    assert "AED 550" in result
    assert "AED 200" not in result


def test_repair_offer_out_of_bounds_rewrites_a_ceiling_regression():
    """Live bug: after the conversation had already come down to AED 550,
    the client said goodbye and re-engaged with a fresh objection, and the
    model reverted to describing the ORIGINAL opening price as a "revised"
    offer -- an offer must never increase once a lower one has been
    stated, regardless of what happens in between."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 550.0

    text = "I can offer a revised rate at AED 900. This reflects our best value while maintaining quality."
    result = full_script_tools.repair_offer_out_of_bounds(conv, text)

    assert "AED 550" in result
    assert "AED 900" not in result


def test_repair_offer_out_of_bounds_leaves_in_bounds_prices_alone():
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 550.0

    text = "Would you like to proceed with AED 550?"
    assert full_script_tools.repair_offer_out_of_bounds(conv, text) == text


def test_repair_offer_out_of_bounds_ignores_unrelated_vat_mentions():
    """Not a blind number scan -- only text anchored to an agreement/offer
    verb (confirm/accept/agree/proceed/offer a rate) is touched, so a
    VAT/total sentence with no such verb is left completely alone."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    text = "Your total is AED 599.5 including VAT and fees."
    assert full_script_tools.repair_offer_out_of_bounds(conv, text) == text


def test_repair_offer_out_of_bounds_leaves_a_correct_gross_total_alone():
    """The gross total is legitimately ABOVE the net ceiling (it includes
    VAT/fees) -- must never be caught by the ceiling check just because
    the phrase happens to mention a rate/total."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 550.0

    text = "The total amount is AED 599.50, which includes AED 550 for the assignment plus VAT and fees."
    assert full_script_tools.repair_offer_out_of_bounds(conv, text) == text


def test_repair_offer_out_of_bounds_no_op_without_a_cached_quote():
    conv = _conv()
    text = "Let me confirm AED 200 and proceed."
    assert full_script_tools.repair_offer_out_of_bounds(conv, text) == text


def test_repair_offer_out_of_bounds_skips_a_negated_rejection():
    """A live bug found while testing THIS fix: "I cannot accept AED 200"
    is correctly REJECTING the client's low offer, not agreeing to it --
    rewriting it to "I cannot accept AED 550" inverts the meaning (now
    falsely rejecting the bot's own real floor). Negated agreement verbs
    must be left completely untouched."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}

    text = "I appreciate your situation, but I cannot accept AED 200 for this assignment. The minimum I can offer is AED 550."
    assert full_script_tools.repair_offer_out_of_bounds(conv, text) == text


def test_repair_offer_out_of_bounds_catches_i_will_do_it_at_phrasing():
    """Engine Room's 2026-08-07 negotiation-integrity report, item 1 --
    real transcript: "Let's not lose this over the difference -- I'll do
    it at AED 500" (break-even was 700) was never rewritten, because the
    old verb list only covered confirm/accept/agree/proceed/offer-a-rate --
    "do it at" is an equally natural, common concession phrasing that
    wasn't covered. A below-floor price stated this way must be caught
    exactly like the others."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 1200.0, "break_even_cost": 700.0}

    text = "Let's not lose this over the difference -- I'll do it at AED 500. Here's your payment link: https://buy.stripe.com/test_x"
    result = full_script_tools.repair_offer_out_of_bounds(conv, text)

    assert "AED 700" in result
    assert "AED 500" not in result


def test_repair_offer_out_of_bounds_catches_heres_your_payment_link_for_phrasing():
    """Same report, same root phrasing gap -- "Here is your secure payment
    link for AED 100" (the entry-15 live incident's own wording) must be
    caught by this function too, not just by the separate payment-amount
    repair that only runs after a payment tool call this turn."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 1200.0, "break_even_cost": 700.0}

    text = "Here is your secure payment link for AED 100 (Including all charges): https://buy.stripe.com/test_x"
    result = full_script_tools.repair_offer_out_of_bounds(conv, text)

    assert "AED 700" in result
    assert "AED 100" not in result


def test_repair_offer_out_of_bounds_catches_bring_it_down_to_phrasing():
    """Found live while testing the walk-away exception: "I can bring this
    down to AED 810.00" (break-even was 900) was never rewritten -- "bring
    ... down to" is an equally natural negotiation phrasing the original
    verb list didn't cover. A client told this number would never actually
    have it honoured (the payment-link floor clamp would silently raise it
    back to break-even), the exact bait-and-switch shape Engine Room's
    report warns about."""
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 1500.0, "break_even_cost": 900.0}

    text = "I can bring this down to AED 810.00 for you. Shall I proceed on that basis?"
    result = full_script_tools.repair_offer_out_of_bounds(conv, text)

    assert "AED 900" in result
    assert "AED 810" not in result


# ─── execute_check_payment_status -- the fix for the ORIGINAL false-
# confirmation bug, reproduced live in full-script mode: the client says
# "i paid" (never having actually paid) and the model, with no tool to
# check reality, invents a confirmation, an Order ID, and even fake login
# credentials. Mirrors support_pipeline._handle_payment_claim exactly. ────


async def test_check_payment_status_no_link_issued_yet():
    config = _config()
    conv = _conv()
    result = await full_script_tools.execute_check_payment_status(
        customer_config=config, conversation=conv, arguments={}
    )
    assert "error" in result


async def test_check_payment_status_already_confirmed_reaffirms_without_recall(monkeypatch):
    """A webhook/poller may have already confirmed it -- re-state from
    stored state, never re-check or re-create the order."""
    called = {"n": 0}

    async def fake_check_once(conversation, *, crm_client=None):
        called["n"] += 1
        return {"amount": 999}

    monkeypatch.setattr(full_script_tools.payment_polling_service, "check_once", fake_check_once)
    config = _config()
    conv = _conv(
        payment_id="pay_1",
        payment_confirmed_at=datetime.now(timezone.utc),
        order_id="order-123",
        negotiated_price=550.0,
    )

    result = await full_script_tools.execute_check_payment_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result["paid"] is True
    assert result["already_confirmed"] is True
    assert result["order_id"] == "order-123"
    assert called["n"] == 0  # never re-checked the gateway for an already-settled payment


async def test_check_payment_status_reports_unpaid_honestly(monkeypatch):
    """Live bug: the client claimed "i paid" without having paid, and the
    model confirmed it anyway with a fabricated Order ID and fake login
    credentials. This must report paid=False so the model tells the truth."""
    async def fake_check_once(conversation, *, crm_client=None):
        return None  # Engine Room says: not settled

    monkeypatch.setattr(full_script_tools.payment_polling_service, "check_once", fake_check_once)
    config = _config()
    conv = _conv(payment_id="pay_2")

    result = await full_script_tools.execute_check_payment_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result == {"paid": False}


async def test_check_payment_status_confirms_a_genuinely_settled_payment(monkeypatch):
    async def fake_check_once(conversation, *, crm_client=None):
        return {"amount": 550.0, "instalment_number": None}

    async def fake_confirm(*, conversation, product_id, crm_client=None):
        conversation.order_id = "order-999"
        return {"order_id": "order-999"}

    monkeypatch.setattr(full_script_tools.payment_polling_service, "check_once", fake_check_once)
    monkeypatch.setattr(
        full_script_tools.order_fulfillment_service, "confirm_payment_and_create_order", fake_confirm
    )
    config = _config()
    conv = _conv(payment_id="pay_3", negotiated_price=550.0)

    result = await full_script_tools.execute_check_payment_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result["paid"] is True
    assert result["order_id"] == "order-999"
    assert result["amount"] == 550.0


async def test_check_payment_status_settled_but_order_creation_fails(monkeypatch):
    """Payment genuinely settled but order finalisation failed -- must
    still say paid=True (true) without inventing an Order ID."""
    async def fake_check_once(conversation, *, crm_client=None):
        return {"amount": 550.0}

    async def fake_confirm(*, conversation, product_id, crm_client=None):
        raise full_script_tools.PaymentConfirmationError("no quote on record")

    monkeypatch.setattr(full_script_tools.payment_polling_service, "check_once", fake_check_once)
    monkeypatch.setattr(
        full_script_tools.order_fulfillment_service, "confirm_payment_and_create_order", fake_confirm
    )
    config = _config()
    conv = _conv(payment_id="pay_4")

    result = await full_script_tools.execute_check_payment_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result["paid"] is True
    assert result["order_pending"] is True
    assert "order_id" not in result


# ─── execute_check_order_status -- full-script mode previously had no tool
# for an ordinary "what's the status of my order" question about an EXISTING
# order (every other tool is scoped to a new task or to a just-sent payment
# link) -- conversation_state.py's own comment flagged the gap directly.
# ────────────────────────────────────────────────────────────────────────


async def test_check_order_status_no_client_no_local_orders_reports_empty():
    """Nothing linked yet and nothing placed via this conversation -- must
    say so honestly rather than the model inventing an order."""
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_check_order_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result["orders"] == []
    assert "note" in result


async def test_check_order_status_uses_real_crm_lookup_when_client_linked(monkeypatch):
    async def fake_get_orders(self, client_id):
        assert client_id == "crm-client-1"
        return [
            {"id": "order-1", "task_name": "Marketing Assignment", "status": "in_progress",
             "deadline": "2026-09-01"},
        ]

    monkeypatch.setattr(CrmClient, "get_orders", fake_get_orders)
    config = _config()
    conv = _conv(crm_client_id="crm-client-1")

    result = await full_script_tools.execute_check_order_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert len(result["orders"]) == 1
    assert result["orders"][0]["id"] == "order-1"


async def test_check_order_status_filters_gateway_placeholder_orders(monkeypatch):
    """Same guard the legacy pipeline applies (CLAUDE.md "Gateway-side
    placeholder orders must never be shown or counted") -- a bare
    task_name="Order" row with no real task must not be surfaced as if it
    were a genuine second order."""
    async def fake_get_orders(self, client_id):
        return [
            {"id": "order-real", "task_name": "Marketing Assignment", "status": "in_progress"},
            {"id": "order-placeholder", "task_name": "Order", "status": "in_progress"},
        ]

    monkeypatch.setattr(CrmClient, "get_orders", fake_get_orders)
    config = _config()
    conv = _conv(crm_client_id="crm-client-1")

    result = await full_script_tools.execute_check_order_status(
        customer_config=config, conversation=conv, arguments={}
    )

    ids = [o["id"] for o in result["orders"]]
    assert "order-real" in ids
    assert "order-placeholder" not in ids


async def test_check_order_status_falls_back_to_local_state_when_crm_lookup_fails(monkeypatch):
    """A conversation that just placed an order itself should still be able
    to answer "what's my order status" even if the separate CRM roster
    lookup fails."""
    async def failing_get_orders(self, client_id):
        raise CrmClientError("boom", error_code="request_failed")

    monkeypatch.setattr(CrmClient, "get_orders", failing_get_orders)
    config = _config()
    conv = _conv(
        crm_client_id="crm-client-1",
        confirmed_order_snapshot={"id": "order-local", "task": "Marketing Assignment", "status": "in_progress"},
    )

    result = await full_script_tools.execute_check_order_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result["orders"] == [conv.confirmed_order_snapshot]


# ─── execute_match_support_scenario -- new integration with Engine Room's
# generic scenario-matching endpoints (2026-08-06 brief). AI_module never
# previously called Engine Room for this; the local question_bank_service.py
# system is a separate feature and untouched by any of this. ─────────────


async def test_match_support_scenario_empty_message_returns_unmatched():
    config = _config()
    conv = _conv()
    result = await full_script_tools.execute_match_support_scenario(
        customer_config=config, conversation=conv, arguments={"client_message": ""}
    )
    assert result == {"matched": False}


async def test_match_support_scenario_no_match_is_not_an_error(monkeypatch):
    async def fake_match(self, *, raw_query):
        return None

    monkeypatch.setattr(CrmClient, "match_scenario", fake_match)
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_match_support_scenario(
        customer_config=config, conversation=conv, arguments={"client_message": "what is the meaning of life"}
    )

    assert result["matched"] is False
    assert "note" in result


async def test_match_support_scenario_returns_response_template_on_match(monkeypatch):
    async def fake_match(self, *, raw_query):
        assert raw_query == "I want to trade in my old car"
        return "TRADE_IN"

    async def fake_list(self):
        return [
            {
                "code": "TRADE_IN",
                "name": "Trade-in enquiry",
                "category": "sales",
                "action": "reply_only",
                "action_params": {},
                "response_template": "We accept trade-ins -- bring your vehicle in for an appraisal.",
            },
            {"code": "OTHER_CODE", "action": "escalate", "response_template": "..."},
        ]

    monkeypatch.setattr(CrmClient, "match_scenario", fake_match)
    monkeypatch.setattr(CrmClient, "list_scenarios", fake_list)
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_match_support_scenario(
        customer_config=config, conversation=conv, arguments={"client_message": "I want to trade in my old car"}
    )

    assert result["matched"] is True
    assert result["scenario_code"] == "TRADE_IN"
    assert result["action"] == "reply_only"
    assert "trade-ins" in result["response_template"]


async def test_match_support_scenario_escalate_action_instructs_escalation_tool(monkeypatch):
    async def fake_match(self, *, raw_query):
        return "PAYMENT_DISPUTE"

    async def fake_list(self):
        return [{"code": "PAYMENT_DISPUTE", "action": "escalate", "response_template": "Let me get a team member."}]

    monkeypatch.setattr(CrmClient, "match_scenario", fake_match)
    monkeypatch.setattr(CrmClient, "list_scenarios", fake_list)
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_match_support_scenario(
        customer_config=config, conversation=conv, arguments={"client_message": "I was charged twice"}
    )

    assert result["matched"] is True
    assert "escalate_to_human" in result["note"]


async def test_match_support_scenario_crm_write_action_never_claims_the_write_happened(monkeypatch):
    """crm_write/log_feedback/create_order have no dedicated tool yet --
    must degrade to reply + notify a human, never claim the write occurred."""
    async def fake_match(self, *, raw_query):
        return "UPDATE_ADDRESS"

    async def fake_list(self):
        return [{"code": "UPDATE_ADDRESS", "action": "crm_write", "response_template": "I'll update that for you."}]

    monkeypatch.setattr(CrmClient, "match_scenario", fake_match)
    monkeypatch.setattr(CrmClient, "list_scenarios", fake_list)
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_match_support_scenario(
        customer_config=config, conversation=conv, arguments={"client_message": "please update my address"}
    )

    assert result["matched"] is True
    assert "notify_only" in result["note"]
    assert "never claim the write happened" in result["note"]


async def test_match_support_scenario_missing_record_degrades_to_unmatched(monkeypatch):
    """A code came back from match but list_scenarios doesn't have it (race/
    mismatch) -- must not fabricate a response_template."""
    async def fake_match(self, *, raw_query):
        return "GHOST_CODE"

    async def fake_list(self):
        return []

    monkeypatch.setattr(CrmClient, "match_scenario", fake_match)
    monkeypatch.setattr(CrmClient, "list_scenarios", fake_list)
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_match_support_scenario(
        customer_config=config, conversation=conv, arguments={"client_message": "some query"}
    )

    assert result["matched"] is False


async def test_check_order_status_includes_completed_orders_from_this_conversation():
    """A returning client's second/third order in the SAME conversation --
    completed_orders is this module's own local archive, populated even
    when no crm_client_id is linked yet."""
    config = _config()
    conv = _conv(
        completed_orders=[
            {"order_id": "order-1", "task": "Marketing Assignment", "status": "delivered"},
        ],
    )

    result = await full_script_tools.execute_check_order_status(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result["orders"] == conv.completed_orders


# ─── execute_record_client_details -- the fix for facts stated in plain
# chat having NO persistent anchor, unlike document-extracted facts (which
# were already reliably remembered via the same state block). A live
# transcript showed the model re-ask for a university/degree the client
# had already given one turn earlier in chat. ──────────────────────────────


async def test_record_client_details_persists_simple_fields():
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"name": "Ahmed", "details": {"university": "FAST University", "degree": "BS"}},
    )

    assert conv.client_name == "Ahmed"
    assert conv.client_attributes == {"university": "FAST University", "degree": "BS"}
    assert set(result["saved"]) == {"name", "university", "degree"}


async def test_record_client_details_persists_task_and_deadline():
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"task": "Marketing Assignment", "deadline_iso": "2026-10-08"},
    )

    assert conv.pending_order_task == "Marketing Assignment"
    assert conv.confirmed_deadline == "08/10/2026"
    assert conv.confirmed_deadline_iso == "2026-10-08"
    assert set(result["saved"]) == {"task", "deadline"}


async def test_record_client_details_ignores_a_malformed_deadline():
    """Never let a bad tool argument corrupt a pricing input -- an
    unparseable deadline_iso is silently skipped rather than stored
    verbatim or raising."""
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"deadline_iso": "next week"},
    )

    assert conv.confirmed_deadline is None
    assert result["saved"] == []


async def test_record_client_details_rejects_a_past_deadline():
    """Live bug: "6 aug 2025" (stated when today was 2026-08-04, a full
    YEAR later) was stored and priced verbatim with no check at all. A
    deadline is a pricing input -- turnaround drives the price -- so a date
    that has already passed is not a deadline."""
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"deadline_iso": "2025-08-06"},
    )

    assert conv.confirmed_deadline is None
    assert conv.confirmed_deadline_iso is None
    assert result["rejected"] == ["deadline"]
    assert "note" in result


async def test_record_client_details_never_overwrites_a_real_deadline_with_a_past_one():
    config = _config()
    conv = _conv(confirmed_deadline="10/10/2026", confirmed_deadline_iso="2026-10-10")

    await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"deadline_iso": "2020-01-01"},
    )

    assert conv.confirmed_deadline_iso == "2026-10-10"  # untouched


async def test_record_client_details_accepts_today_as_the_deadline():
    """A same-day rush order is legitimate -- only a date strictly BEFORE
    today is rejected."""
    from datetime import date

    config = _config()
    conv = _conv()
    today_iso = date.today().isoformat()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"deadline_iso": today_iso}
    )

    assert conv.confirmed_deadline_iso == today_iso
    assert result["saved"] == ["deadline"]


async def test_record_client_details_no_op_when_nothing_given():
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={}
    )

    assert result == {"saved": []}


async def test_record_client_details_partial_update_only_touches_given_fields():
    config = _config()
    conv = _conv(client_name="Existing Name")

    await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"details": {"university": "Middlesex University"}}
    )

    assert conv.client_name == "Existing Name"  # untouched
    assert conv.client_attributes == {"university": "Middlesex University"}


# ─── record_client_details -- generic `details` attribute store ───────────
# Full-script mode has no fixed profile-field list (no "university"/
# "degree"/"nationality" params) -- ANY business's Full Script can ask the
# bot to collect ANY attribute, keyed by whatever name it uses, and it lands
# in Conversation.client_attributes generically. There is deliberately no
# plausibility validation here (an earlier revision validated "university"/
# "nationality" specifically, which was itself hardcoded to one business's
# field names) -- CORE_SYSTEM_PROMPT's "MAKE SURE A DETAIL GOES INTO THE
# RIGHT FIELD" rule is the only defence against a wrong-field guess now.


async def test_record_client_details_stores_arbitrary_attributes():
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"details": {"company": "Acme Corp", "industry": "retail"}},
    )

    assert conv.client_attributes == {"company": "Acme Corp", "industry": "retail"}
    assert set(result["saved"]) == {"company", "industry"}


async def test_record_client_details_merges_into_existing_attributes():
    config = _config()
    conv = _conv(client_attributes={"university": "ARU"})

    await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"details": {"degree": "MBA"}}
    )

    assert conv.client_attributes == {"university": "ARU", "degree": "MBA"}


async def test_record_client_details_can_overwrite_an_existing_attribute():
    """No plausibility gate on generic attributes -- the model's own prompt-
    level judgment is the only defence now, a deliberate trade-off."""
    config = _config()
    conv = _conv(client_attributes={"university": "ARU"})

    await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"details": {"university": "Sussex University"}}
    )

    assert conv.client_attributes == {"university": "Sussex University"}


async def test_record_client_details_ignores_blank_or_null_attribute_values():
    config = _config()
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=config,
        conversation=conv,
        arguments={"details": {"company": "  ", "industry": None}},
    )

    assert conv.client_attributes == {}
    assert result["saved"] == []


# ─── recording a NEW task after a prior order was paid starts a new order
# cycle, even when the pricing tool is never re-called for it -- live bug:
# the model reused a cached price for the second task (per the
# `[Pricing status]` reinforcement's old wording) and never called
# execute_pricing_lookup again, so the reset that lived only there never
# ran; the second order's payment came back reporting the FIRST order's
# Order ID and no second CRM order was ever created. ────────────────────────


async def test_recording_a_new_task_after_a_paid_order_resets_settled_state():
    config = _config()
    conv = _conv(pending_order_task="Marketing Assignment")
    conv.payment_confirmed_at = datetime.now(timezone.utc)
    conv.payment_id = "pay-order-1"
    conv.order_id = "order-1"
    conv.confirmed_order_snapshot = {"order_id": "order-1"}
    conv.payment_link = "https://pay.example/order-1"
    conv.payment_link_amount = 900.0
    conv.negotiated_price = 900.0
    conv.lowest_offered_price = 900.0

    await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"task": "Essay"}
    )

    assert conv.pending_order_task == "Essay"
    assert conv.payment_confirmed_at is None
    assert conv.payment_id is None
    assert conv.order_id is None
    assert conv.confirmed_order_snapshot is None
    assert conv.payment_link is None
    assert conv.payment_link_amount is None
    assert conv.negotiated_price is None
    assert conv.lowest_offered_price is None


async def test_recording_the_same_task_again_after_payment_does_not_reset():
    """The model re-stating the SAME task verbatim mid-conversation (a
    normal occurrence) must not wipe a just-confirmed order out from under
    itself -- compared case-insensitively."""
    config = _config()
    conv = _conv(pending_order_task="Marketing Assignment")
    conv.payment_confirmed_at = datetime.now(timezone.utc)
    conv.order_id = "order-1"

    await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"task": "marketing assignment"}
    )

    assert conv.payment_confirmed_at is not None
    assert conv.order_id == "order-1"


async def test_recording_a_task_before_any_payment_never_resets():
    config = _config()
    conv = _conv()  # no prior order at all

    await full_script_tools.execute_record_client_details(
        customer_config=config, conversation=conv, arguments={"task": "Marketing Assignment"}
    )

    assert conv.pending_order_task == "Marketing Assignment"
    assert conv.payment_confirmed_at is None


# ─── execute_preview_instalment_plan -- requires a real deadline ───────────
# Live bug: the model proposed (and confirmed) an instalment schedule with
# NO deadline ever collected -- both due dates were silently computed off
# Engine Room's own days-from-now fallback, and the model separately
# claimed the order was "urgent" with nothing to base that on.


async def test_preview_instalment_plan_requires_a_deadline(monkeypatch):
    called = {"n": 0}

    async def fake_calculate(self, **kwargs):
        called["n"] += 1
        return {"calculated_instalments": []}

    monkeypatch.setattr(CrmClient, "calculate_instalment_plan", fake_calculate)
    config = _config()
    conv = _conv()  # no confirmed_deadline_iso

    result = await full_script_tools.execute_preview_instalment_plan(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 550.0, "order_type": "single_assignment", "plan_type": "split"},
    )

    assert "error" in result
    assert called["n"] == 0  # never even reached Engine Room without a real deadline
    assert conv.full_script_pending_instalment_params is None


async def test_preview_instalment_plan_proceeds_once_a_deadline_is_on_file(monkeypatch):
    async def fake_calculate(self, **kwargs):
        return {"calculated_instalments": [{"instalment_number": 1, "amount": 275.0, "due_date": "2026-08-03"}]}

    monkeypatch.setattr(CrmClient, "calculate_instalment_plan", fake_calculate)
    config = _config()
    conv = _conv(confirmed_deadline_iso="2026-09-01")

    result = await full_script_tools.execute_preview_instalment_plan(
        customer_config=config,
        conversation=conv,
        arguments={"net_amount": 550.0, "order_type": "single_assignment", "plan_type": "split"},
    )

    assert "error" not in result
    assert conv.full_script_pending_instalment_params is not None


# ─── redact_pricing_ladder_disclosure ─────────────────────────────────────

_LADDER_DUMP_TEXT = (
    "Here is the pricing breakdown for your Marketing Assignment:\n"
    "Opening Price: AED 900\n"
    "Second Offer: AED 800\n"
    "Third Offer: AED 700\n"
    "Break-Even Price: AED 550\n"
    "Would you like to proceed with the opening price or discuss further?"
)


def test_break_even_label_alone_is_always_redacted():
    conv = _conv(last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"})
    text = "Our absolute break-even price is AED 550. Would you like to proceed?"
    result = full_script_tools.redact_pricing_ladder_disclosure(conv, text)
    assert "break" not in result.lower()
    assert "550" not in result
    assert "900" in result  # falls back to the opening price, never break_even


def test_full_ladder_dump_is_redacted_to_a_single_current_price():
    conv = _conv(last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"})
    result = full_script_tools.redact_pricing_ladder_disclosure(conv, _LADDER_DUMP_TEXT)
    assert "Break-Even" not in result
    assert "Second Offer" not in result
    assert "Third Offer" not in result
    assert "550" not in result


def test_redaction_prefers_lowest_offered_price_over_opening():
    conv = _conv(
        last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"},
        lowest_offered_price=800.0,
    )
    result = full_script_tools.redact_pricing_ladder_disclosure(conv, _LADDER_DUMP_TEXT)
    assert "800" in result
    assert "900" not in result


def test_single_natural_stage_mention_is_not_redacted():
    # "second offer" appears once, in ordinary conversational wording --
    # not the ladder-dump shape (2+ distinct internal labels) -- so this
    # must pass through untouched.
    conv = _conv(last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"})
    text = "As a special second offer, I can do this for AED 800. Shall I proceed?"
    assert full_script_tools.redact_pricing_ladder_disclosure(conv, text) == text


def test_ordinary_single_price_reply_is_untouched():
    conv = _conv(last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"})
    text = "Our price for this is AED 900. Would you like to proceed?"
    assert full_script_tools.redact_pricing_ladder_disclosure(conv, text) == text


def test_redaction_uses_product_default_currency_when_quote_has_none():
    # Engine Room's real /pricing/calculate response carries no `currency`
    # key at all -- without a fallback, format_money renders "$" for a
    # product that actually prices in AED.
    conv = _conv(
        last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0},
        lowest_offered_price=550.0,
    )
    config = _config(default_currency="AED")
    result = full_script_tools.redact_pricing_ladder_disclosure(
        conv, "This is our break-even price.", customer_config=config
    )
    assert "AED 550" in result
    assert "$" not in result


# ─── redact_fabricated_payment_link ────────────────────────────────────────


def test_stale_link_from_a_previous_order_is_redacted():
    """Live bug: after the new-order-cycle reset correctly cleared
    payment_link to None for a third order, the model never called
    create_payment_link this turn and instead composed a reply containing
    a PREVIOUS order's already-paid link, re-typed with randomised
    capitalisation. `repair_payment_link` alone can't catch this -- it only
    fixes casing on a link that matches the stored one, and nothing was
    stored yet."""
    conv = _conv(payment_link=None)
    text = (
        "You can complete your payment using the following link: "
        "[Payment Link](Https://Buy.strIpe.com/test_3CIaEW0Ci9WH6MZ5GwGUM3C)."
    )
    result = full_script_tools.redact_fabricated_payment_link(conv, text)
    assert "buy.stripe.com" not in result.lower()
    assert result == "One moment — let me get that payment link ready for you."


def test_link_matching_the_stored_one_case_insensitively_is_untouched():
    conv = _conv(payment_link="https://buy.stripe.com/test_realone123")
    text = "Here is your link: HTTPS://BUY.STRIPE.COM/test_realone123"
    assert full_script_tools.redact_fabricated_payment_link(conv, text) == text


def test_reply_with_no_url_at_all_is_untouched():
    conv = _conv(payment_link=None)
    text = "Sure, I can help with that."
    assert full_script_tools.redact_fabricated_payment_link(conv, text) == text


def test_link_unrelated_to_any_stored_link_is_also_redacted():
    conv = _conv(payment_link="https://buy.stripe.com/test_realone123")
    text = "Here is your link: https://buy.stripe.com/test_completely_different"
    result = full_script_tools.redact_fabricated_payment_link(conv, text)
    assert "test_completely_different" not in result


# ─── "the client has to have actually agreed" gate on the payment tools ──
# Live transcript, DBA thesis, ladder held at break-even (AED 3,800): the
# client wrote "2500 is my final price dear take it or leave it" -- a
# counter-offer -- and the reply restated 3,800 WITH a payment link
# attached. A link is a close; issuing one while the client is still
# moving on price bills them for a figure they just refused.


async def _link_stub(monkeypatch, captured: dict | None = None):
    async def fake_create_link(self, **kwargs):
        if captured is not None:
            captured.update(kwargs)
        return {"checkout_url": "https://buy.stripe.com/test_gate", "payment_id": "pay_g"}

    async def fake_resolve(response):
        return response.get("checkout_url")

    monkeypatch.setattr(CrmClient, "create_payment_link", fake_create_link)
    monkeypatch.setattr(full_script_tools, "_resolved_payment_link", fake_resolve)


def _negotiating_conv() -> Conversation:
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 6000.0, "break_even_cost": 3800.0}
    conv.lowest_offered_price = 3800.0
    conv.client_negotiating_this_turn = True
    conv.client_agreed_this_turn = False
    return conv


async def test_payment_link_refused_while_the_client_is_still_negotiating(monkeypatch):
    called = {}
    await _link_stub(monkeypatch, called)
    conv = _negotiating_conv()

    result = await full_script_tools.execute_payment_link(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3800.0, "payment_method": "stripe"},
    )

    assert result["error_code"] == "client_has_not_agreed"
    assert called == {}  # no gateway call at all
    assert conv.payment_link is None


async def test_payment_link_issued_once_the_same_turn_also_carries_agreement(monkeypatch):
    await _link_stub(monkeypatch)
    conv = _negotiating_conv()
    # An objection AND an acceptance in one message ("still pricey, but ok
    # go ahead") must not be blocked -- refusing a real agreement costs the
    # sale outright, so the gate only fires on objection with no acceptance.
    conv.client_agreed_this_turn = True

    result = await full_script_tools.execute_payment_link(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3800.0, "payment_method": "stripe"},
    )

    assert result["payment_link"] == "https://buy.stripe.com/test_gate"


async def test_payment_link_gate_stands_aside_for_the_walk_away_acceptance(monkeypatch):
    """"Accept their figure and send the link" is the script's own answer to
    a client leaving at break-even -- that turn IS objection-shaped, so the
    gate must not be what blocks the one link it asks for."""
    captured = {}
    await _link_stub(monkeypatch, captured)
    conv = _negotiating_conv()
    conv.client_stated_budget = 3000.0
    conv.client_walk_away_signal = True

    result = await full_script_tools.execute_payment_link(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3000.0, "payment_method": "stripe"},
    )

    assert result["net_amount"] == 3000.0
    assert captured["amount"] == 3000.0


async def test_payment_link_unaffected_when_no_negotiation_signal_is_set(monkeypatch):
    """Every conversation predating these per-turn fields, and every turn
    that simply isn't an objection, must behave exactly as before."""
    await _link_stub(monkeypatch)
    conv = _conv()
    conv.last_quoted_price = {"opening_price": 900.0, "break_even_cost": 550.0}
    conv.lowest_offered_price = 700.0

    result = await full_script_tools.execute_payment_link(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 700.0, "payment_method": "stripe"},
    )

    assert result["net_amount"] == 700.0


# ─── VAT/fee rates come from the quote, not from the model's arithmetic ──


def test_quoted_fee_rates_read_from_the_pricing_response():
    conv = _conv()
    conv.last_quoted_price = {
        "opening_price": 6000.0,
        "opening_total": {"vat_percentage": 5.0, "transaction_fee_percentage": 4.0},
    }
    assert full_script_tools._quoted_fee_rates(conv) == (5.0, 4.0)


def test_quoted_fee_rates_none_without_a_total_block():
    assert full_script_tools._quoted_fee_rates(_conv()) == (None, None)


def test_resolve_fee_percent_prefers_the_quote_over_the_model():
    assert full_script_tools._resolve_fee_percent(0.0, 5.0) == 5.0


def test_resolve_fee_percent_reads_a_fraction_as_the_percentage_it_means():
    # The Full Script states "VAT rate: 0.05"; copied verbatim into a field
    # documented as a percent that is 0.05%, which is how a client came to
    # be told a 3,800 total on a quote carrying 5% VAT and a 4% fee.
    assert full_script_tools._resolve_fee_percent(0.05, None) == 5.0


def test_resolve_fee_percent_passes_a_real_percentage_through():
    assert full_script_tools._resolve_fee_percent(5.0, None) == 5.0
    assert full_script_tools._resolve_fee_percent(None, None) == 0.0


async def test_payment_link_applies_the_quoted_vat_and_fee_when_the_model_omits_them(monkeypatch):
    captured = {}
    await _link_stub(monkeypatch, captured)
    conv = _conv()
    conv.last_quoted_price = {
        "opening_price": 6000.0,
        "break_even_cost": 3800.0,
        "opening_total": {"vat_percentage": 5.0, "transaction_fee_percentage": 4.0},
    }
    conv.lowest_offered_price = 3800.0
    conv.client_agreed_this_turn = True

    result = await full_script_tools.execute_payment_link(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3800.0, "payment_method": "stripe"},
    )

    assert result["net_amount"] == 3800.0          # the link is minted for NET
    assert result["vat_amount"] == 190.0
    assert result["transaction_fee_amount"] == 152.0
    assert result["gross_amount"] == 4142.0        # what the client must be told
    assert captured["amount"] == 3800.0


# ─── An accepted below-floor price stays accepted ────────────────────────
# Live transcript: the client walked away at break-even AED 3,800, was
# rescued at their own AED 3,000 and sent a link for it, then asked for an
# instalment plan in the very next message. That turn carried no walk-away
# wording, so the per-turn exception no longer applied, the ordinary floor
# clamped the plan total back up, and they were shown a schedule totalling
# AED 3,800 and told it was "the lowest the system allows" -- for a price
# they had already been given in writing.


def test_walk_away_floor_survives_the_turn_that_earned_it():
    conv = _conv(accepted_below_floor_price=3000.0)
    assert full_script_tools._walk_away_budget_floor(conv, 3800.0) == 3000.0


def test_accepted_floor_needs_no_walk_away_signal_or_budget_on_file():
    """The signal is per-turn by design and the budget can be cleared; the
    concession is neither -- it has been invoiced."""
    conv = _conv(
        accepted_below_floor_price=3000.0,
        client_walk_away_signal=False,
        client_stated_budget=None,
        lowest_offered_price=3000.0,
    )
    assert full_script_tools._walk_away_budget_floor(conv, 3800.0) == 3000.0


def test_an_accepted_price_at_or_above_the_floor_changes_nothing():
    conv = _conv(accepted_below_floor_price=4000.0)
    assert full_script_tools._walk_away_budget_floor(conv, 3800.0) == 3800.0


async def test_payment_link_records_a_below_floor_rescue_as_the_new_floor(monkeypatch):
    await _link_stub(monkeypatch)
    conv = _negotiating_conv()
    conv.client_stated_budget = 3000.0
    conv.client_walk_away_signal = True

    await full_script_tools.execute_payment_link(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3000.0, "payment_method": "stripe"},
    )

    assert conv.accepted_below_floor_price == 3000.0


async def test_the_instalment_preview_after_a_rescue_splits_the_agreed_price(monkeypatch):
    """The whole point: the plan totals what the client agreed, not the floor."""
    captured = {}

    async def fake_calculate(self, **kwargs):
        captured.update(kwargs)
        return {"calculated_instalments": [
            {"instalment_number": 1, "amount": 1500.0, "due_date": "2026-08-10"},
            {"instalment_number": 2, "amount": 1500.0, "due_date": "2027-08-07"},
        ]}

    monkeypatch.setattr(CrmClient, "calculate_instalment_plan", fake_calculate)
    conv = _conv(
        confirmed_deadline_iso="2028-08-02",
        accepted_below_floor_price=3000.0,
        lowest_offered_price=3000.0,
        negotiated_price=3000.0,
    )
    conv.last_quoted_price = {
        "task_name": "DBA Thesis", "opening_price": 6000.0, "break_even_cost": 3800.0,
    }

    result = await full_script_tools.execute_preview_instalment_plan(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3000.0, "order_type": "DBA Thesis", "plan_type": "50/50"},
    )

    assert result["total_amount"] == 3000.0
    assert captured["total_amount"] == 3000.0
    assert result["clamped_to_break_even"] is False


async def test_a_stale_higher_total_is_pulled_back_down_to_the_agreed_price(monkeypatch):
    """Belt and braces: even if the model asks for the pre-rescue figure, the
    ceiling still caps the plan at what the client agreed."""
    captured = {}

    async def fake_calculate(self, **kwargs):
        captured.update(kwargs)
        return {"calculated_instalments": []}

    monkeypatch.setattr(CrmClient, "calculate_instalment_plan", fake_calculate)
    conv = _conv(
        confirmed_deadline_iso="2028-08-02",
        accepted_below_floor_price=3000.0,
        lowest_offered_price=3000.0,
    )
    conv.last_quoted_price = {"opening_price": 6000.0, "break_even_cost": 3800.0}

    result = await full_script_tools.execute_preview_instalment_plan(
        customer_config=_config(),
        conversation=conv,
        arguments={"net_amount": 3800.0, "order_type": "DBA Thesis", "plan_type": "chapter-wise"},
    )

    assert captured["total_amount"] == 3000.0
    assert "3000" in result["note"]


# ─── `details` must never shadow a field the guardrails read ─────────────
# Live transcript: "within 3 years" was resolved to 2029-08-10 correctly and
# confirmed with the client twice, but saved as
# details={"deadline_iso": "2029-08-10"} instead of the dedicated argument.
# `confirmed_deadline_iso` stayed None, the pricing lookup refused with
# `deadline_unresolved`, and the client was told "the system isn't
# recognizing your deadline" and escalated -- on an order the bot had every
# single detail for.


async def test_a_deadline_recorded_under_details_still_reaches_the_real_field():
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=_config(),
        conversation=conv,
        arguments={"details": {"deadline_iso": "2029-08-10", "word_count_or_pages": "800 pages"}},
    )

    assert conv.confirmed_deadline_iso == "2029-08-10"
    # The free-form detail beside it is still stored as an attribute.
    assert conv.client_attributes["word_count_or_pages"] == "800 pages"
    # ...and the promoted one is not ALSO left in the bag, or the two copies
    # can drift apart.
    assert "deadline_iso" not in conv.client_attributes
    assert "error" not in result


@pytest.mark.parametrize(
    "key",
    ["deadline", "deadline_date", "due_date", "Delivery Date", "submission_date"],
)
async def test_ordinary_synonyms_for_the_deadline_are_promoted_too(key):
    conv = _conv()

    await full_script_tools.execute_record_client_details(
        customer_config=_config(), conversation=conv,
        arguments={"details": {key: "2029-08-10"}},
    )

    assert conv.confirmed_deadline_iso == "2029-08-10"


async def test_a_promoted_deadline_faces_the_same_past_date_check():
    """Promotion routes the value through the real argument, so it inherits
    the validation -- a past date must still be refused, not stored."""
    conv = _conv()

    result = await full_script_tools.execute_record_client_details(
        customer_config=_config(), conversation=conv,
        arguments={"details": {"deadline": "2020-01-01"}},
    )

    assert conv.confirmed_deadline_iso is None
    assert "past" in str(result).lower()


async def test_an_explicit_argument_always_beats_a_details_entry():
    conv = _conv()

    await full_script_tools.execute_record_client_details(
        customer_config=_config(), conversation=conv,
        arguments={"deadline_iso": "2027-01-15", "details": {"deadline": "2029-08-10"}},
    )

    assert conv.confirmed_deadline_iso == "2027-01-15"


async def test_a_business_specific_detail_is_left_alone():
    """The bag is the whole point for anything the script defines itself --
    promotion must only ever claim the handful of names code reads."""
    conv = _conv()

    await full_script_tools.execute_record_client_details(
        customer_config=_config(), conversation=conv,
        arguments={"details": {
            "university": "Cardiff Metropolitan University",
            "degree_programme": "DBA",
            "trade_in_vehicle": "2019 Corolla",
        }},
    )

    assert conv.client_attributes["university"] == "Cardiff Metropolitan University"
    assert conv.client_attributes["degree_programme"] == "DBA"
    assert conv.client_attributes["trade_in_vehicle"] == "2019 Corolla"
    assert conv.confirmed_deadline_iso is None


async def test_a_task_named_under_details_becomes_the_pricing_key():
    conv = _conv()

    await full_script_tools.execute_record_client_details(
        customer_config=_config(), conversation=conv,
        arguments={"details": {"task_name": "DBA Thesis"}},
    )

    assert conv.pending_order_task == "DBA Thesis"


async def test_a_conversation_already_holding_the_date_in_the_bag_self_heals(monkeypatch):
    """Conversations recorded before the promotion existed still have the
    real date in `client_attributes` and would otherwise be permanently
    unquotable -- the exact state the live transcript ended in."""
    calls = {}

    async def fake_calculate(self, **kwargs):
        calls.update(kwargs)
        return {"opening_price": 6000.0, "break_even_cost": 3800.0, "currency": "AED"}

    monkeypatch.setattr(CrmClient, "calculate_pricing", fake_calculate)
    conv = _conv(client_region="UAE")
    conv.client_attributes = {"deadline_iso": "2029-08-10", "university": "Cardiff Met"}

    await full_script_tools.execute_pricing_lookup(
        customer_config=_config(), conversation=conv,
        arguments={"task_name": "DBA Thesis"},
    )

    assert conv.confirmed_deadline_iso == "2029-08-10"
    assert conv.confirmed_deadline == "10/08/2029"
    assert calls, "the pricing call must actually happen once the date is recovered"


def test_recovery_ignores_a_past_or_unparseable_attribute():
    conv = _conv()
    conv.client_attributes = {"deadline": "not a date"}
    assert full_script_tools._recover_deadline_from_attributes(conv) is None

    conv.client_attributes = {"deadline": "2020-01-01"}
    assert full_script_tools._recover_deadline_from_attributes(conv) is None
    assert conv.confirmed_deadline_iso is None


def test_recovery_never_overwrites_a_real_recorded_deadline():
    conv = _conv(confirmed_deadline_iso="2027-01-15")
    conv.client_attributes = {"deadline": "2029-08-10"}
    assert full_script_tools._recover_deadline_from_attributes(conv) is None
    assert conv.confirmed_deadline_iso == "2027-01-15"
