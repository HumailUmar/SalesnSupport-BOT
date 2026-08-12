"""DSS Sales Bot Script v2 — the opening sequence, end to end.

``test_sales_flow_stage_machine.py`` covers the stages AFTER intake (deadline
gate, negotiation, payment) and pre-satisfies S1/S2 to get there. This file is
the other half: it walks the script's actual OPENING — client identification
(S1) and information gathering (S2) — through the real pipeline, with the
gates live.

Reuses the mock Engine Room and fixtures the other sales suites use.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import sales_intake, support_pipeline
from tests.conftest import _make_user
from tests.mocks import engine_room as mock_engine_room


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    """Route every CrmClient call at the in-process mock Engine Room."""
    client = mock_engine_room.build_async_client()
    original_init = support_pipeline.CrmClient.__init__

    def _patched_init(self, **kwargs):
        kwargs.setdefault("http_client", client)
        original_init(self, **kwargs)

    monkeypatch.setattr(support_pipeline.CrmClient, "__init__", _patched_init)
    yield client
    await client.aclose()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"script-flow-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="DSS", user_id=user.id, enabled=True, **overrides)
    await product.insert()
    return product


async def _new_conversation(product: CustomerConfig, **fields) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=product.id, status="ACTIVE", **fields
    )
    await conversation.insert()
    return conversation.id


async def _say(conversation_id: str, product: CustomerConfig, text: str):
    """One client turn through the real router; returns the RouteResult."""
    message = Message(conversation_id=conversation_id, role="USER", content=text)
    await message.insert()
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    if result is not None and result.verbatim_reply:
        await Message(
            conversation_id=conversation_id, role="ASSISTANT", content=result.verbatim_reply
        ).insert()
    return result


# ═══ S1 — client identification ══════════════════════════════════════════

@pytest.mark.asyncio
async def test_first_sales_message_asks_whether_they_have_ordered_before(_crm_double):
    """S1 "If No Record Found": 'Agent asks: "Have you placed an order with
    us before?"' -- and it must come BEFORE any price."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product)

    result = await _say(conversation_id, product, "I need help with an assignment")

    assert result is not None
    assert result.verbatim_reply == support_pipeline.CLIENT_TYPE_QUESTION
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type_asked is True
    assert conversation.last_quoted_price is None  # nothing priced yet


@pytest.mark.asyncio
async def test_a_bare_greeting_is_not_interrogated(_crm_double):
    """S2: "Collection is conversational — not a form." Opening five profile
    questions at someone who only said "hi" is the failure mode that rule
    exists to prevent, so the gates wait for actual sales intent."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product)

    result = await _say(conversation_id, product, "hi")

    assert result is None or result.verbatim_reply != support_pipeline.CLIENT_TYPE_QUESTION
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type_asked is False


@pytest.mark.asyncio
async def test_answering_yes_looks_their_orders_up(_crm_double):
    """S1's "if yes" no longer demands an Order ID: the number they are
    messaging from already links to their CRM record, so the bot looks it up
    and hands over to Support Bot Script §3. With no record on file it says so
    and falls back to the script's own "treat as new client"."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product)
    await _say(conversation_id, product, "I need help with an assignment")

    result = await _say(conversation_id, product, "yes")

    assert result is not None
    assert result.verbatim_reply == support_pipeline.NO_PRIOR_ORDERS_MESSAGE
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "new"


@pytest.mark.asyncio
async def test_answering_no_proceeds_as_a_new_client_into_intake(_crm_double):
    """S1: "If no -> treat as new client, quote from pricing table" -- which
    means falling through to S2's information gathering, not to a price."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product)
    await _say(conversation_id, product, "I need help with an assignment")

    result = await _say(conversation_id, product, "no")

    assert result is not None
    assert result.verbatim_reply == sales_intake.QUESTION_NAME_AND_REFERRAL
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "new"


# ═══ S2 — information gathering ══════════════════════════════════════════

@pytest.mark.asyncio
async def test_intake_asks_the_script_fields_before_quoting(_crm_double):
    """The core divergence this build closed: the bot used to open with
    "what's your deadline?" and quote. S2 requires name + referral source,
    university, degree programme and nationality first."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product, client_type="new", client_type_asked=True)

    r1 = await _say(conversation_id, product, "how much for a business management report?")
    assert r1.verbatim_reply == sales_intake.QUESTION_NAME_AND_REFERRAL

    r2 = await _say(conversation_id, product, "I'm Sara, my friend referred me")
    assert r2.verbatim_reply == sales_intake.QUESTION_UNIVERSITY

    r3 = await _say(conversation_id, product, "University of Bolton")
    assert r3.verbatim_reply == sales_intake.QUESTION_DEGREE

    r4 = await _say(conversation_id, product, "MBA")
    assert r4.verbatim_reply == sales_intake.QUESTION_NATIONALITY

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_name == "Sara"
    assert conversation.referral_source == "friend"
    assert "bolton" in (conversation.client_university or "").lower()
    assert conversation.client_degree == "MBA"
    assert conversation.last_quoted_price is None  # still no price


@pytest.mark.asyncio
async def test_everything_volunteered_at_once_skips_straight_past_intake(_crm_double):
    """"The bot never asks for the same information twice" -- a client who
    front-loads every field must not be walked through five questions."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product, client_type="new", client_type_asked=True)

    result = await _say(
        conversation_id,
        product,
        "Hi, I'm Sara from the University of Bolton, doing an MBA, I'm Emirati. "
        "My friend referred me. I need a business management report.",
    )

    # The subject is that NO intake question is asked -- whatever the bot
    # replies (a quote, a deadline ask, or a general LLM turn), it must not
    # be asking for something the client just told it.
    reply = (result.verbatim_reply if result is not None else "") or ""
    for question in (
        sales_intake.QUESTION_NAME_AND_REFERRAL,
        sales_intake.QUESTION_UNIVERSITY,
        sales_intake.QUESTION_DEGREE,
        sales_intake.QUESTION_NATIONALITY,
    ):
        assert reply != question
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_name == "Sara"
    assert conversation.client_degree == "MBA"
    assert conversation.client_nationality is not None


@pytest.mark.asyncio
async def test_nationality_refusal_is_not_insisted_upon(_crm_double):
    """S2: "If client is not willing to confirm nationality or referral
    source -- do not insist, proceed without it"."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="Bolton",
        client_degree="MBA",
        intake_fields_asked=["name", "referral_source", "university", "degree"],
    )

    asked = await _say(conversation_id, product, "how much for a report?")
    assert asked.verbatim_reply == sales_intake.QUESTION_NATIONALITY

    result = await _say(conversation_id, product, "prefer not to say")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_nationality_declined is True
    assert result is None or result.verbatim_reply != sales_intake.QUESTION_NATIONALITY


@pytest.mark.asyncio
async def test_stated_nationality_sets_the_pricing_region(_crm_double):
    """S2/S3: nationality picks the pricing SHEET (UAE vs International). A
    stated nationality outranks the phone-number inference."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="Bolton",
        client_degree="MBA",
        intake_fields_asked=["name", "referral_source", "university", "degree"],
    )
    await _say(conversation_id, product, "how much for a report?")
    await _say(conversation_id, product, "I'm Pakistani")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_nationality is not None
    assert conversation.client_region == "International"


@pytest.mark.asyncio
async def test_recurring_client_skips_intake_entirely(_crm_double):
    """S1: a recurring client is quoted "immediately -- no need to ask".
    Re-asking a returning client for their university is exactly the
    "never asks for the same information twice" violation the BRD calls out."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product, client_type="recurring", confirmed_deadline="24/07/2026"
    )

    result = await _say(conversation_id, product, "how much for an essay?")

    assert result is not None
    for question in (
        support_pipeline.CLIENT_TYPE_QUESTION,
        sales_intake.QUESTION_NAME_AND_REFERRAL,
        sales_intake.QUESTION_UNIVERSITY,
    ):
        assert result.verbatim_reply != question


# ═══ S2 special case — University of Europe ══════════════════════════════

@pytest.mark.asyncio
async def test_university_of_europe_asks_for_the_programme_level(_crm_double):
    """S2: 'When the agent detects client is from University of Europe:
    Ask: "Are you on a Bachelors or Masters programme?"' -- UOE is priced
    per semester, so this question decides the whole pricing model."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="University of Europe",
        client_degree="MBA",
        client_nationality="UAE",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )

    result = await _say(conversation_id, product, "how much for my assignments?")

    assert result is not None
    assert "Bachelors or Masters" in result.verbatim_reply

    answered = await _say(conversation_id, product, "masters")
    conversation = await Conversation.get(conversation_id)
    assert conversation.uoe_programme_level == "masters"
    assert conversation.order_type == "semester_package"
    assert answered is None or "Bachelors or Masters" not in (answered.verbatim_reply or "")


@pytest.mark.asyncio
async def test_other_universities_are_never_semester_priced(_crm_double):
    """S2/S3: "UOE is the ONLY university with semester-based pricing. All
    other universities are quoted per assignment." Regression guard."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="University of Bolton",
        client_degree="MBA",
        client_nationality="UAE",
        confirmed_deadline="24/07/2026",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )

    result = await _say(conversation_id, product, "how much for a report?")

    assert result is not None
    assert "Bachelors or Masters" not in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.uoe_programme_level is None
    assert conversation.order_type != "semester_package"


# ═══ S3/S5 — VAT, fees, and the gross payment link ═══════════════════════

@pytest.mark.asyncio
async def test_payment_link_is_issued_for_the_gross_amount(_crm_double):
    """S3: "Final amount = agreed price + 5% VAT + 4% transaction fee"; S5:
    that gross is what the link charges, with the breakdown shown."""
    product = await _seed_product(vat_percent=5.0, transaction_fee_percent=4.0)
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="Bolton",
        client_degree="MBA",
        client_nationality="UAE",
        confirmed_deadline="24/07/2026",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )
    quote = await _say(conversation_id, product, "how much for an essay?")
    assert quote is not None and quote.extra_data.get("quoted_amount") == 100.0

    result = await _say(conversation_id, product, "ok let's proceed")

    assert result is not None
    # Mock opening price is 100 -> +5 VAT +4 fee = 109.
    assert result.extra_data["net_amount"] == 100.0
    assert result.extra_data["vat_amount"] == 5.0
    assert result.extra_data["transaction_fee_amount"] == 4.0
    assert result.extra_data["quoted_amount"] == 109.0
    assert "VAT" in result.verbatim_reply
    assert "transaction fee" in result.verbatim_reply

    conversation = await Conversation.get(conversation_id)
    assert conversation.gross_amount == 109.0
    assert conversation.payment_link_amount == 109.0


@pytest.mark.asyncio
async def test_vat_is_not_applied_to_an_intermediate_negotiation_offer(_crm_double):
    """S3: "Applied to final agreed price only — after all negotiation is
    complete." A ladder stage quoted gross would look 9% worse than the
    script intends at every step."""
    product = await _seed_product(vat_percent=5.0, transaction_fee_percent=4.0)
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="Bolton",
        client_degree="MBA",
        client_nationality="UAE",
        confirmed_deadline="24/07/2026",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )
    quote = await _say(conversation_id, product, "how much for an essay?")

    assert "109" not in quote.verbatim_reply
    assert quote.extra_data["quoted_amount"] == 100.0
    conversation = await Conversation.get(conversation_id)
    assert conversation.gross_amount is None  # nothing agreed yet


# ═══ S12 "Module Not Fully Listed in Pricing Table" ═════════════════════


@pytest.mark.asyncio
async def test_unpriceable_whole_module_escalates_as_a_bundle(_crm_double, monkeypatch):
    """S12: "If a client asks for a whole module but some assignments are
    missing from the table: Escalate to human agent for manual pricing. Do
    not guess or estimate missing assignment prices."

    Gets its own escalation reason, distinct from a single unpriceable task,
    so the human knows they are being asked to price a BUNDLE. And it must
    not fall into the "what's the assignment?" clarify-once branch -- asking
    that is the wrong question when the client just said they want all of
    them, and it would only loop.
    """
    from app.mongo.documents.escalation_event import EscalationEvent
    from app.services.crm_client import CrmClient, CrmClientError

    product = await _seed_product()
    conversation_id = await _new_conversation(
        product,
        client_type="new",
        client_type_asked=True,
        client_name="Sara",
        client_university="Bolton",
        client_degree="MBA",
        client_nationality="UAE",
        confirmed_deadline="24/07/2026",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )

    async def _not_found(*args, **kwargs):
        raise CrmClientError("no rule", error_code="pricing_not_found", status_code=404)

    monkeypatch.setattr(CrmClient, "get_pricing_quote", _not_found)

    result = await _say(
        conversation_id, product, "I want the whole module, all assignments for the course"
    )

    assert result is not None
    assert result.extra_data.get("escalation_reason") == (
        support_pipeline.REASON_MODULE_NOT_FULLY_PRICED
    )
    # Not the single-task clarify question.
    assert "what's the assignment" not in result.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.order_type == "module_bundle"
    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert [e.reason for e in events] == [support_pipeline.REASON_MODULE_NOT_FULLY_PRICED]


# ═══ Regression: the reported "it keeps asking things I already said" bug ══
# Live transcript. The client opened with everything the bot needed; it asked
# the S1 question, and because that question RETURNS immediately the intake
# capture never ran — so every fact was discarded and the bot then asked for
# the name, university, degree and nationality one at a time. The client
# replied "i already told you", and THAT got stored as the university.


@pytest.mark.asyncio
async def test_a_full_opening_message_is_captured_even_though_s1_asks_first(_crm_double):
    """Capture must happen BEFORE the S1 question returns."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product)

    result = await _say(
        conversation_id,
        product,
        "Hi, I'm Ahmed from the University of Leicester, doing a BSc, I'm "
        "Emirati. My friend referred me. I need a Business Management "
        "Assignment by 20 August 2026.",
    )

    # S1 still asks -- new vs recurring must be known before any price.
    assert result is not None
    assert result.verbatim_reply == support_pipeline.CLIENT_TYPE_QUESTION

    # ...but nothing the client said was thrown away.
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_name == "Ahmed"
    assert "leicester" in (conversation.client_university or "").lower()
    assert (conversation.client_degree or "").upper().startswith("BSC")
    assert conversation.client_nationality is not None
    assert conversation.referral_source is not None
    # The DEADLINE too -- same early-return bug lost it, so the bot asked for
    # a date the client had already given.
    assert conversation.confirmed_deadline is not None


@pytest.mark.asyncio
async def test_after_answering_s1_no_intake_question_is_asked(_crm_double):
    """The whole point: a client who front-loaded everything answers exactly
    one question (S1) and is then quoted."""
    from app.services import sales_intake

    product = await _seed_product()
    conversation_id = await _new_conversation(product)
    await _say(
        conversation_id,
        product,
        "Hi, I'm Ahmed from the University of Leicester, doing a BSc, I'm "
        "Emirati. My friend referred me. I need a Business Management "
        "Assignment by 20 August 2026.",
    )

    result = await _say(conversation_id, product, "no")

    reply = (result.verbatim_reply if result else "") or ""
    for question in (
        sales_intake.QUESTION_NAME_AND_REFERRAL,
        sales_intake.QUESTION_UNIVERSITY,
        sales_intake.QUESTION_DEGREE,
        sales_intake.QUESTION_NATIONALITY,
    ):
        assert reply != question, f"re-asked: {question}"


@pytest.mark.asyncio
async def test_a_complaint_never_becomes_the_university(_crm_double):
    """"i already told you" answering the university question must not be
    stored as the university."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product, client_type="new", client_type_asked=True, client_name="Ahmed",
        intake_fields_asked=["name", "referral_source"],
    )
    asked = await _say(conversation_id, product, "how much for a marketing assignment?")
    assert asked is not None

    await _say(conversation_id, product, "i already told you")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_university != "i already told you"
    assert conversation.client_university is None


@pytest.mark.asyncio
async def test_facts_volunteered_before_sales_intent_are_still_captured(_crm_double):
    """A name given in a greeting -- before the gates open -- must survive to
    the moment intake actually runs."""
    product = await _seed_product()
    conversation_id = await _new_conversation(product)

    await _say(conversation_id, product, "hi, I'm Sara")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_name == "Sara"


# ═══ Deadlines must pin ONE future date ═════════════════════════════════


@pytest.mark.asyncio
async def test_a_year_less_date_is_not_accepted_and_the_format_is_asked_for(_crm_double):
    """"due 20 August" does not identify a day. It used to be stored verbatim
    with no ISO form, so urgency and instalment-deadline validation silently
    skipped it — and the client was never told the year was missing."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product, client_type="new", client_type_asked=True,
        client_name="Sara", client_university="Bolton", client_degree="MBA",
        client_nationality="UAE",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )

    result = await _say(
        conversation_id, product, "Business Management Assignment, 3000 words, due 20 August"
    )

    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline is None  # not stored
    # And the ask must say what format is needed, or the client just guesses
    # again and we burn another round trip.
    assert result is not None
    assert "year" in result.verbatim_reply.lower()


@pytest.mark.asyncio
async def test_a_past_date_is_rejected_and_re_asked(_crm_double):
    """A date that has already gone is not a deadline. It used to be dropped
    silently, so the client heard nothing about it and was later asked for a
    deadline as if they had never given one."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product, client_type="new", client_type_asked=True,
        client_name="Sara", client_university="Bolton", client_degree="MBA",
        client_nationality="UAE",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )

    result = await _say(
        conversation_id, product, "Marketing Assignment due 20/08/2019"
    )

    assert result is not None
    assert result.extra_data.get("deadline_in_past") == "20/08/2019"
    assert "passed" in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline is None


@pytest.mark.asyncio
async def test_an_accepted_deadline_is_stored_in_ddmmyyyy(_crm_double):
    """Whatever form the client uses, one canonical stored format."""
    product = await _seed_product()
    conversation_id = await _new_conversation(
        product, client_type="new", client_type_asked=True,
        client_name="Sara", client_university="Bolton", client_degree="MBA",
        client_nationality="UAE",
        intake_fields_asked=["name", "referral_source", "university", "degree", "nationality"],
    )

    await _say(conversation_id, product, "Marketing Assignment due aug 20 2026")

    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline == "20/08/2026"
    assert conversation.confirmed_deadline_iso == "2026-08-20"
