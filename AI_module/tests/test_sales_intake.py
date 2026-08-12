"""DSS Sales Bot Script v2 §S1/S2 — client identification and information
gathering.

Pure unit tests: ``sales_intake`` duck-types the conversation, so nothing here
needs Mongo. The integration side (the gate actually intercepting a quote)
lives in ``test_sales_flow_stage_machine.py``.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import sales_intake


def _conv(**kwargs) -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE", **kwargs)


# ─── Detectors ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("I'm Sara", "Sara"),
        ("my name is Ahmed Khan", "Ahmed Khan"),
        ("this is Fatima", "Fatima"),
        ("call me Bilal", "Bilal"),
        # States, not names -- these used to be stored as the client's name.
        ("I'm interested", None),
        ("I am from Dubai", None),
        ("i'm looking for help", None),
        # A bare capitalised word is far more often a university or a month.
        ("Bolton", None),
        ("July", None),
    ],
)
def test_detect_name(text, expected):
    assert sales_intake.detect_name(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("my friend referred me", "friend"),
        ("I was referred by Ali", "Ali"),
        ("found you on instagram", "instagram"),
        ("heard about you from a classmate", "classmate"),
        ("no one", None),
        ("", None),
    ],
)
def test_detect_referral_source(text, expected):
    assert sales_intake.detect_referral_source(text) == expected


@pytest.mark.parametrize(
    "text,expected_contains",
    [
        ("I study at the University of Bolton", "University Of Bolton"),
        ("Anglia Ruskin University", "Anglia Ruskin University"),
        ("I'm at ARU", "ARU"),
        ("uclan", "Uclan"),
        ("University of Leicester", "University Of Leicester"),
    ],
)
def test_detect_university(text, expected_contains):
    result = sales_intake.detect_university(text)
    assert result is not None
    assert expected_contains.lower() in result.lower()


def test_detect_university_rejects_non_answers():
    assert sales_intake.detect_university("no") is None
    assert sales_intake.detect_university("why do you need that") is None


@pytest.mark.parametrize(
    "value,is_uoe",
    [
        ("University of Europe", True),
        ("UoE", True),
        ("uni of europe", True),
        ("University of Bolton", False),
        ("ARU", False),
        (None, False),
    ],
)
def test_is_university_of_europe(value, is_uoe):
    """S2/S3: "UOE is the ONLY university with semester-based pricing. All
    other universities are quoted per assignment." -- so this detector
    decides whether a whole alternative pricing model applies."""
    assert sales_intake.is_university_of_europe(value) is is_uoe


@pytest.mark.parametrize(
    "text,expected",
    [
        ("bachelors", "bachelors"),
        ("I'm on the Bachelor's programme", "bachelors"),
        ("undergrad", "bachelors"),
        ("masters", "masters"),
        ("MBA", "masters"),
        ("MSc", "masters"),
        ("postgraduate", "masters"),
        ("no idea", None),
    ],
)
def test_detect_uoe_programme_level(text, expected):
    assert sales_intake.detect_uoe_programme_level(text) == expected


@pytest.mark.parametrize(
    "text,expected_starts",
    [
        ("MBA", "MBA"),
        ("I'm doing an MSc Healthcare", "MSC HEALTHCARE"),
        ("DBA", "DBA"),
        ("studying a bachelors degree", "BACHELORS DEGREE"),
    ],
)
def test_detect_degree(text, expected_starts):
    result = sales_intake.detect_degree(text)
    assert result is not None
    assert result.upper().startswith(expected_starts)


@pytest.mark.parametrize(
    "text,expected_region",
    [
        ("UAE", "UAE"),
        ("I'm Emirati", "UAE"),
        ("I live in Dubai", "UAE"),
        ("Pakistani", "International"),
        ("I'm from India", "International"),
    ],
)
def test_nationality_maps_to_pricing_region(text, expected_region):
    """S2/S3: nationality selects the pricing SHEET (UAE vs International).

    Goes through ``capture_from_message`` with the nationality question open,
    because that is the only path a BARE answer ("Pakistani") is trusted on:
    ``detect_nationality`` deliberately refuses to claim short unlabelled
    replies on its own, or the answer to the DEGREE question ("MBA") would be
    filed as a nationality and pick a pricing sheet off a degree abbreviation.
    """
    conversation = _conv()
    sales_intake.question_for(conversation, sales_intake.FIELD_NATIONALITY)
    sales_intake.capture_from_message(conversation, text)
    assert conversation.client_nationality is not None
    assert sales_intake.nationality_to_region(conversation.client_nationality) == expected_region


def test_a_short_answer_to_another_question_is_never_a_nationality():
    """Regression: "MBA" answering the degree question was captured as the
    client's nationality, silently ending intake a question early."""
    assert sales_intake.detect_nationality("MBA") is None
    assert sales_intake.detect_nationality("Bolton") is None


def test_unknown_nationality_has_no_region_opinion():
    """"If nationality not confirmed -- check client phone number country
    code": an absent nationality must leave the phone-derived region alone,
    never override it with a guess."""
    assert sales_intake.nationality_to_region(None) is None


@pytest.mark.parametrize(
    "text",
    ["no", "idk", "I don't know", "why", "does it matter", "prefer not to say", "-", "?"],
)
def test_looks_like_non_answer(text):
    assert sales_intake.looks_like_non_answer(text) is True


def test_non_answer_does_not_swallow_real_answers():
    """Whole-message membership, never substring: "Nottingham" starts with
    "no" and is a university."""
    assert sales_intake.looks_like_non_answer("Nottingham Trent") is False
    assert sales_intake.looks_like_non_answer("no one referred me, I found you") is False


# ─── State machine ──────────────────────────────────────────────────────

def test_asks_the_script_questions_in_order():
    """S2 lists the fields in a fixed order; name and referral share ONE
    question ("May I know your name and who referred you to us?")."""
    conversation = _conv()
    assert sales_intake.next_missing_field(conversation) == sales_intake.FIELD_NAME
    assert sales_intake.question_for(conversation, sales_intake.FIELD_NAME) == (
        "May I know your name and who referred you to us?"
    )
    # Asking for the name latches the referral too -- it must not be asked
    # again as a separate question straight afterwards.
    conversation.client_name = "Sara"
    assert sales_intake.next_missing_field(conversation) == sales_intake.FIELD_UNIVERSITY

    sales_intake.question_for(conversation, sales_intake.FIELD_UNIVERSITY)
    conversation.client_university = "Bolton"
    assert sales_intake.next_missing_field(conversation) == sales_intake.FIELD_DEGREE

    sales_intake.question_for(conversation, sales_intake.FIELD_DEGREE)
    conversation.client_degree = "MBA"
    assert sales_intake.next_missing_field(conversation) == sales_intake.FIELD_NATIONALITY

    sales_intake.question_for(conversation, sales_intake.FIELD_NATIONALITY)
    conversation.client_nationality = "UAE"
    assert sales_intake.next_missing_field(conversation) is None
    assert sales_intake.is_complete(conversation) is True


def test_one_message_can_answer_several_fields():
    """"Collection is conversational — not a form": a client who volunteers
    four things in one sentence must have all four captured from that single
    turn, not one per round trip."""
    conversation = _conv()
    captured = sales_intake.capture_from_message(
        conversation, "Hi, I'm Sara, my friend referred me. I'm at Bolton doing an MBA."
    )
    assert set(captured) >= {
        sales_intake.FIELD_NAME,
        sales_intake.FIELD_REFERRAL,
        sales_intake.FIELD_UNIVERSITY,
        sales_intake.FIELD_DEGREE,
    }
    assert conversation.client_name == "Sara"
    assert conversation.referral_source == "friend"
    assert "bolton" in (conversation.client_university or "").lower()
    assert conversation.client_degree == "MBA"


def test_capture_never_overwrites_an_existing_answer():
    conversation = _conv(client_name="Sara", client_university="Bolton")
    sales_intake.capture_from_message(conversation, "I'm Ahmed at ARU")
    assert conversation.client_name == "Sara"
    assert conversation.client_university == "Bolton"


def test_bare_reply_is_attributed_to_the_open_question():
    """A one-word answer the generic detector can't parse is still the
    client's answer when it is the question currently on the table."""
    conversation = _conv()
    sales_intake.question_for(conversation, sales_intake.FIELD_UNIVERSITY)
    sales_intake.capture_from_message(conversation, "Sunderland")
    assert conversation.client_university == "Sunderland"
    assert conversation.pending_intake_field is None


def test_bare_reply_is_not_attributed_when_no_question_is_open():
    """A university NAME is still recognised anywhere (it is unambiguous), but
    an unremarkable bare word must not be filed as an answer to a question
    nobody asked."""
    conversation = _conv()
    sales_intake.capture_from_message(conversation, "Tuesday")
    assert conversation.client_university is None
    assert conversation.client_degree is None


def test_soft_fields_are_asked_once_and_never_insisted_upon():
    """S2: "If client is not willing to confirm nationality or referral
    source -- do not insist, proceed without it."."""
    conversation = _conv(client_name="Sara", client_university="Bolton", client_degree="MBA")
    assert sales_intake.next_missing_field(conversation) == sales_intake.FIELD_NATIONALITY
    sales_intake.question_for(conversation, sales_intake.FIELD_NATIONALITY)

    sales_intake.mark_declined(conversation, sales_intake.FIELD_NATIONALITY)
    assert conversation.client_nationality_declined is True
    assert conversation.client_nationality is None
    # Declined means DONE -- the funnel proceeds without it, and the phone
    # number decides the pricing region as the script intends.
    assert sales_intake.is_complete(conversation) is True


def test_hard_fields_stop_after_the_reask_cap():
    """§4.4's "never re-ask the same question more than twice" applies here
    too -- past the cap the field is abandoned (degrading the pricing match),
    never escalated: a missing university is a worse quote, not a lead that
    needs a human."""
    conversation = _conv(client_name="Sara")
    for _ in range(sales_intake.MAX_INTAKE_REASKS + 1):
        assert sales_intake.next_missing_field(conversation) == sales_intake.FIELD_UNIVERSITY
        sales_intake.question_for(conversation, sales_intake.FIELD_UNIVERSITY)
    assert sales_intake.next_missing_field(conversation) != sales_intake.FIELD_UNIVERSITY


def test_known_facts_summary_reports_only_what_was_captured():
    """The LLM state block must never claim a fact nobody stated."""
    conversation = _conv(client_name="Sara", client_degree="MBA")
    summary = sales_intake.known_facts_summary(conversation)
    assert "name: Sara" in summary
    assert "degree: MBA" in summary
    assert "university" not in summary
    assert sales_intake.known_facts_summary(_conv()) == ""


# ═══ S2 "Manual Team Entry — Sales Rep Portal Check" ═════════════════════

def test_parses_the_scripted_team_entry_format():
    """The exact format S2 specifies:
    "Task: [Task Name] | University: [University] | Degree: [Degree] |
     Nationality: [UAE/International]"."""
    entry = sales_intake.parse_team_entry(
        "Task: Business Management Report | University: University of Bolton "
        "| Degree: MBA | Nationality: UAE"
    )
    assert entry == {
        "task": "Business Management Report",
        "university": "University of Bolton",
        "degree": "MBA",
        "nationality": "UAE",
    }


def test_placeholders_left_in_are_treated_as_unknown():
    """A rep who leaves a field's placeholder in means "I don't have this",
    not a degree literally called "[Degree]"."""
    entry = sales_intake.parse_team_entry(
        "Task: Essay | University: [University] | Degree: MSc | Nationality: International"
    )
    assert "university" not in entry
    assert entry["degree"] == "MSc"


def test_a_partial_entry_is_still_accepted():
    """Strict about the pipe-delimited SHAPE, not about which keys are
    present -- a rep who only has two facts still gets a usable entry."""
    assert sales_intake.parse_team_entry("University: ARU | Degree: DBA") == {
        "university": "ARU",
        "degree": "DBA",
    }


@pytest.mark.parametrize(
    "text",
    [
        "my deadline is: friday",
        "Task: essay",  # one key, no pipe
        "Task: essay University: Bolton",  # no pipe delimiter
        "can you help me with this: a report on marketing",
        "",
    ],
)
def test_ordinary_messages_are_not_team_entries(text):
    """A false positive here would let a conversational sentence overwrite
    the pricing inputs."""
    assert sales_intake.parse_team_entry(text) is None


def test_team_entry_overwrites_what_the_bot_inferred():
    """Team entry is authoritative -- a rep sends one precisely because what
    the bot inferred from chat was wrong or missing."""
    conversation = _conv(client_university="Bolton", client_degree="MBA")
    changed = sales_intake.apply_team_entry(
        conversation, {"university": "ARU", "degree": "DBA", "task": "DBA Thesis"}
    )
    assert set(changed) == {"university", "degree", "task"}
    assert conversation.client_university == "ARU"
    assert conversation.client_degree == "DBA"
    assert conversation.pending_order_task == "DBA Thesis"


def test_team_entry_closes_the_intake_questions_it_answers():
    """The rep looked these up; the bot must not turn round and ask the
    client for them."""
    conversation = _conv()
    sales_intake.question_for(conversation, sales_intake.FIELD_UNIVERSITY)
    sales_intake.apply_team_entry(conversation, {"university": "ARU", "degree": "DBA"})
    assert conversation.pending_intake_field is None
    assert sales_intake.next_missing_field(conversation) != sales_intake.FIELD_UNIVERSITY


# ═══ S2 Scenario B — "Client Does Not Know Their Task" ═══════════════════

@pytest.mark.parametrize(
    "text",
    [
        "i dont know my task",
        "I don't know what assignment is due",
        "not sure what assignment is due",
        "no idea what the topic is",
        "what is due?",
        "can you check my portal",
    ],
)
def test_unknown_task_is_detected(text):
    assert sales_intake.looks_like_unknown_task(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "I don't know",  # answering some other question
        "do you do referencing?",
        "not sure about the price",
        "I need an essay on marketing",
    ],
)
def test_unknown_task_requires_a_task_noun(text):
    """A bare "I don't know" answering an unrelated question must not divert
    the conversation into a credentials request -- the most sensitive thing
    this bot ever asks for."""
    assert sales_intake.looks_like_unknown_task(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "username: sara123 password: hunter2",
        "login: s.ahmed pwd: Str0ng!",
        "password = abc123, username = sara",
    ],
)
def test_portal_credentials_are_recognised(text):
    assert sales_intake.looks_like_portal_credentials(text) is True


@pytest.mark.parametrize(
    "text",
    ["my username is on the portal", "I forgot my password", "the deadline is 24/07/2026"],
)
def test_ordinary_mentions_are_not_credentials(text):
    assert sales_intake.looks_like_portal_credentials(text) is False


def test_portal_messages_are_the_scripted_wording():
    """S2 Scenario B gives these lines verbatim, including the
    confidentiality reassurance the script requires alongside the offer."""
    assert "securely log in and retrieve your task details" in sales_intake.PORTAL_OFFER_MESSAGE
    assert "utmost confidentiality" in sales_intake.PORTAL_OFFER_MESSAGE
    assert sales_intake.PORTAL_CREDENTIALS_ACKNOWLEDGEMENT == (
        "Thank you, I have received your credentials. Let me retrieve your due "
        "assignment details now."
    )


# ═══ "I already told you" is a COMPLAINT, never an answer ════════════════
# Live transcript: the bot asked for the university, the client replied
# "i already told" (because they had), and that string was stored AS the
# university. The next question got "i already told you", stored as the
# degree. The sidebar read `Ahmad · i already told · i already told you`, and
# the pricing lookup was keyed on a complaint.


@pytest.mark.parametrize(
    "text",
    [
        "i already told",
        "i already told you",
        "I already told you that",
        "i said that",
        "as i mentioned",
        "as I said earlier",
        "i told u already",
        "check above",
        "see my previous message",
        "you already have it",
        "i gave you that",
        "same as before",
        "i answered that already",
    ],
)
def test_already_answered_replies_are_rejected(text):
    assert sales_intake.looks_like_already_answered(text) is True
    assert sales_intake.looks_like_non_answer(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "University of Leicester",
        "ARU",
        "MBA",
        "BSc Business Management",
        "Emirati",
        "my friend",
        "Instagram",
        "Sara",
        # Contains "that" and "you" but is a genuine answer.
        "the one that you asked about is Bolton",
    ],
)
def test_genuine_answers_are_not_mistaken_for_complaints(text):
    """A false positive here refuses to capture a real answer, which is how
    the bot ends up asking the same question three times."""
    assert sales_intake.looks_like_already_answered(text) is False


def test_a_complaint_is_never_stored_as_a_field_value():
    """The end-to-end guarantee: whatever the client says, a complaint never
    reaches a field the pricing lookup reads."""
    conversation = _conv()
    sales_intake.question_for(conversation, sales_intake.FIELD_UNIVERSITY)
    sales_intake.capture_from_message(conversation, "i already told you")
    assert conversation.client_university is None
    assert sales_intake._bare_answer("i already told you", sales_intake.FIELD_UNIVERSITY) is None
