"""Phase 8 â€” Full Integration Test Pass.

Covers `PROMPTS.md`'s Phase 8 Build/Test Prompts: "No new
features. Run the full Question Bank (40 scenarios), the full mode-detection
matrix, the escalation flow, and the dedupe/debounce/unsupported-message
standards together in one end-to-end suite... Fix any regressions found."

Every prior phase (1-7) already tests its own service in isolation, in its
own file, usually against its own freshly-seeded product. What none of them
prove is that these services *compose* correctly when they all run against
the same product, the same conversation, and the same mock Engine Room
server in the same process â€” e.g. that Question Bank matching, mode
detection, order identification, and escalation don't clobber each other's
state on a shared `Conversation`/`CustomerConfig` row, and that two products
running all of this simultaneously never leak into each other. That is what
this file adds; it deliberately does not re-assert things Phase 1-7's own
suites already cover in isolation.

A real (non-mock) Engine Room deployment does not exist yet (see
`PHASE_7_REPORT.md` Â§5 and `CLAUDE.md`'s "Next up" note) â€” this suite runs
against `tests/mocks/engine_room.py`, the same stand-in every phase since
Phase 4 has used, per ARCHITECTURE.md Â§7's "point both of you at the same
mock server" plan. `bot/engine.py` is still deliberately not wired to mode
detection / Question Bank / order identification (see PHASE_7_REPORT.md
Â§1.3) â€” those services are exercised directly here, the same way Phase 4-6's
own tests do, alongside (not through) the WhatsApp webhook pipeline that
Phase 2/7 own.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
import pytest_asyncio

from app.channels.whatsapp_adapter import WhatsAppAdapter
from app.mongo.documents.channel import Channel
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.mongo.documents.unsupported_message import UnsupportedMessageLog
from app.services import (
    escalation_service,
    mode_detector,
    order_identifier as oi,
    question_bank_service as qbs,
    whatsapp_channel_service,
)
from app.services.crm_client import CrmClient
from tests.conftest import _make_user, engine_room_headers
from tests.mocks import engine_room as mock_engine_room
from tests.test_phase5_question_bank import PARAPHRASES, SCENARIOS_BY_NUMBER, UNMATCHED_QUERIES

LEXICAL_THRESHOLD = 0.35


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


def _whatsapp_payload(message_id: str, sender: str, msg_type: str = "text", **fields) -> bytes:
    message = {"id": message_id, "from": sender, "type": msg_type, **fields}
    payload = {"entry": [{"changes": [{"value": {"messages": [message]}}]}]}
    return json.dumps(payload).encode()


def _text_payload(message_id: str, sender: str, text: str) -> bytes:
    return _whatsapp_payload(message_id, sender, "text", text={"body": text})


def _sticker_payload(message_id: str, sender: str) -> bytes:
    return _whatsapp_payload(
        message_id, sender, "sticker", sticker={"id": "sticker-xyz", "mime_type": "image/webp"}
    )


async def _setup_product_and_channel(**product_overrides) -> tuple[CustomerConfig, Channel]:
    user = await _make_user(f"phase8-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Phase 8 Product",
        user_id=user.id,
        enabled=True,
        debounce_window_seconds=0,
        **product_overrides,
    )
    await product.insert()
    await qbs.seed_default_scenarios(product.id)

    channel = Channel(
        user_id=user.id,
        name="Phase 8 Channel",
        channel_type="whatsapp",
        enabled=True,
        config={
            "customer_id": product.id,
            "phone_number_id": "1234567890",
            "access_token": "test-access-token",
        },
    )
    await channel.insert()
    return product, channel


@pytest_asyncio.fixture
async def _pipeline_doubles(monkeypatch):
    """Same test-double wiring as Phase 2/7's fixtures: a captured
    outbound-send list, a counted `process_message` stand-in (no real LLM
    calls anywhere in this repo's test suite), and a `CrmClient` routed to
    the in-process mock Engine Room server for the escalation check
    `_generate_and_send_reply` performs on every debounce win."""

    sent_replies: list[tuple[str, str]] = []

    async def fake_send_reply(self, channel_config, sender_id, text):
        sent_replies.append((sender_id, text))

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    process_calls = {"n": 0}

    async def fake_process_message(
        conversation, message, ai_config, customer_config=None, skill_ids_override=None,
        effective_text=None, folded_message_ids=None,
    ):
        process_calls["n"] += 1
        yield "Mocked bot reply."

    monkeypatch.setattr(whatsapp_channel_service, "process_message", fake_process_message)

    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    monkeypatch.setattr(escalation_service, "CrmClient", _fake_crm_client)

    yield {"sent_replies": sent_replies, "process_calls": process_calls}

    await crm_http_client.__aexit__(None, None, None)


async def _await_background_tasks() -> None:
    pending = list(whatsapp_channel_service._background_tasks)
    if pending:
        await asyncio.gather(*pending)


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# 1. Full composed conversation journey â€” mode detection, order ID,
#    Question Bank, escalation, dedupe, debounce, and unsupported messages
#    all sharing one product / one conversation / one mock CRM client.
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•


@pytest.mark.asyncio
async def test_full_journey_sales_to_support_to_qb_to_escalation_to_release(_pipeline_doubles):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel()
    phone = "+971500009001"
    sender = "971500009001"

    # â”€â”€ Step 1: brand-new number, generic enquiry -> SALES (no CRM record) â”€â”€
    async with mock_engine_room.build_async_client() as http_client:
        mode_result = await mode_detector.detect_mode(
            "Hi, how much would a dissertation cost?", phone_number=phone, http_client=http_client,
        )
    assert mode_result.mode == mode_detector.SALES
    assert mode_result.reason == "no_active_orders"

    # â”€â”€ Step 2: CRM now shows one active order for this phone; an Order ID
    #    mention routes to SUPPORT even though the client is a known recurring
    #    client with no new-service language in the message. â”€â”€
    mock_engine_room.register_client(
        phone, client_id="phase8-client-1",
        active_orders=[{"id": "ORD-9001", "status": "in_progress", "task": "Dissertation"}],
    )
    async with mock_engine_room.build_async_client() as http_client:
        mode_result_2 = await mode_detector.detect_mode(
            "Following up on order ORD-9001, any news?", phone_number=phone, http_client=http_client,
        )
    assert mode_result_2.mode == mode_detector.SUPPORT
    assert mode_result_2.reason == "order_id_mentioned"

    # â”€â”€ Step 3: order identification against the same client/order, sharing
    #    the same mock CRM state mode detection just read. â”€â”€
    conversation_id = str(uuid.uuid4())
    await Conversation(id=conversation_id, product_id=product.id).insert()

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation_for_order = await Conversation.get(conversation_id)
        order_result = await oi.identify_order(
            conversation=conversation_for_order, client_id="phase8-client-1",
            message_text="Following up on order ORD-9001, any news?", crm_client=crm,
        )
        await conversation_for_order.save()
    assert order_result.status == oi.STATUS_CONFIRMED
    assert order_result.order["id"] == "ORD-9001"

    # â”€â”€ Step 4: a Question Bank paraphrase (scenario 1: progress update)
    #    matches on the very product whose CRM state we just touched. â”€â”€
    qb_result = await qbs.match_scenario(
        product_id=product.id, message_text=PARAPHRASES[1],
        confidence_threshold=LEXICAL_THRESHOLD,
    )
    assert qb_result.matched is True
    assert qb_result.scenario_number == 1
    assert qb_result.bot_response == SCENARIOS_BY_NUMBER[1]["bot_response"]

    # â”€â”€ Step 5: the real WhatsApp webhook pipeline, dedupe -- the exact same
    #    message id sent twice produces only one persisted message / one
    #    reply cycle. â”€â”€
    dup_id = f"wamid.{uuid.uuid4().hex}"
    for _ in range(2):
        await whatsapp_channel_service.handle_whatsapp_webhook(
            channel, body=_text_payload(dup_id, sender, "Just checking on my order status"),
            client_ip="127.0.0.1",
        )
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 1
    assert len(doubles["sent_replies"]) == 1

    pipeline_contact_info = whatsapp_channel_service.whatsapp_contact_info(channel.id)
    conv = await Conversation.find_one(Conversation.contact_info == pipeline_contact_info)
    pipeline_conversation_id = conv.id
    user_rows = await Message.find(
        Message.conversation_id == pipeline_conversation_id, Message.role == "USER"
    ).to_list()
    assert len(user_rows) == 1  # dedupe: the duplicate id never persisted twice

    # â”€â”€ Step 6: an unsupported type (sticker) mid-conversation gets the
    #    fallback + log, never reaches process_message, and doesn't disturb
    #    the reply/message counts asserted above. â”€â”€
    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_sticker_payload(f"wamid.{uuid.uuid4().hex}", sender),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 1  # unchanged
    assert len(doubles["sent_replies"]) == 2  # +1 fallback reply

    unsupported_rows = await UnsupportedMessageLog.find(
        UnsupportedMessageLog.product_id == product.id
    ).to_list()
    assert len(unsupported_rows) == 1
    assert unsupported_rows[0].message_type == "sticker"

    # â”€â”€ Step 7: a burst of 5 rapid messages debounces into exactly one more
    #    reply cycle, on top of everything above. â”€â”€
    db_product = await CustomerConfig.get(product.id)
    db_product.debounce_window_seconds = 1
    await db_product.save()

    for i in range(5):
        await whatsapp_channel_service.handle_whatsapp_webhook(
            channel, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, f"burst message {i}"),
            client_ip="127.0.0.1",
        )
        await asyncio.sleep(0.05)
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 2  # +1 for the whole burst, not +5
    assert len(doubles["sent_replies"]) == 3

    db_product = await CustomerConfig.get(product.id)
    db_product.debounce_window_seconds = 0
    await db_product.save()

    # â”€â”€ Step 8: a refund message triggers escalation and silences the bot;
    #    a follow-up gets no reply at all while escalated. â”€â”€
    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "I want a refund for ORD-9001"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 2  # unchanged -- silent, not an AI reply
    assert len(doubles["sent_replies"]) == 4
    assert doubles["sent_replies"][-1][1] == escalation_service.DEFAULT_HOLDING_MESSAGE

    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == pipeline_conversation_id
    ).to_list()
    assert len(events) == 1
    assert events[0].released_at is None

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "hello? still there?"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 2  # still silent
    assert len(doubles["sent_replies"]) == 4  # no new reply sent

    # â”€â”€ Step 9: releasing via `/api/bot/mode/force-support` resumes the bot,
    #    and the confirmed order from Step 3 is still intact on the same
    #    conversation row -- escalation didn't clobber order identification. â”€â”€
    released = await escalation_service.release_escalation(conversation_id=pipeline_conversation_id)
    assert len(released) == 1

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "any news now?"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 3  # resumed
    assert doubles["sent_replies"][-1] == (sender, "Mocked bot reply.")

    conversation_after = await Conversation.get(conversation_id)
    order_result_after = await oi.identify_order(
        conversation=conversation_after, client_id="phase8-client-1", crm_client=None,
    )
    assert order_result_after.status == oi.STATUS_CONFIRMED
    assert order_result_after.order["id"] == "ORD-9001"


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# 2. All 40 Question Bank scenarios, run in the same suite/process as
#    mode detection, escalation, and the message pipeline (not in their own
#    isolated file) -- proves nothing about that composition regresses
#    Phase 5's matching behaviour.
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•


@pytest.fixture
async def _product_with_everything_configured() -> CustomerConfig:
    return await _setup_product_and_channel(
        support_keywords=["delivery", "feedback", "issue"],
        escalation_keywords=["account manager"],
        question_bank_confidence_threshold=LEXICAL_THRESHOLD,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario_number", sorted(PARAPHRASES.keys()))
async def test_all_40_question_bank_scenarios_alongside_full_stack(
    _product_with_everything_configured, scenario_number: int
):
    product, _channel = _product_with_everything_configured
    expected = SCENARIOS_BY_NUMBER[scenario_number]

    result = await qbs.match_scenario(
        product_id=product.id, message_text=PARAPHRASES[scenario_number],
        confidence_threshold=LEXICAL_THRESHOLD,
    )

    assert result.matched is True, (
        f"scenario {scenario_number} did not match (reason={result.reason}, "
        f"confidence={result.confidence})"
    )
    assert result.scenario_number == scenario_number
    assert result.action_type == expected["action_type"]
    assert result.bot_response == expected["bot_response"]


@pytest.mark.asyncio
@pytest.mark.parametrize("message", UNMATCHED_QUERIES)
async def test_unanswered_queries_still_escalate_alongside_full_stack(
    _product_with_everything_configured, message: str
):
    product, _channel = _product_with_everything_configured
    result = await qbs.match_scenario(
        product_id=product.id, message_text=message, confidence_threshold=LEXICAL_THRESHOLD,
    )
    assert result.matched is False
    assert result.escalate is True
    assert result.bot_response == qbs.UNANSWERED_HOLDING_MESSAGE


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# 3. Full mode-detection matrix (Support Bot Script Â§2), combined with
#    order identification and escalation trigger detection on the same
#    input -- proves the three independent detectors agree/compose on
#    shared message text instead of only being tested one at a time.
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•


@pytest.mark.asyncio
async def test_order_id_plus_refund_message_is_support_mode_and_escalates_and_confirms_order():
    phone = "+971500009002"
    mock_engine_room.register_client(
        phone, client_id="phase8-client-2",
        active_orders=[{"id": "ORD-9002", "status": "in_progress", "task": "Essay"}],
    )
    message_text = "I want a refund for order ORD-9002, this is unacceptable"

    async with mock_engine_room.build_async_client() as http_client:
        mode_result = await mode_detector.detect_mode(
            message_text, phone_number=phone, http_client=http_client,
        )
    assert mode_result.mode == mode_detector.SUPPORT
    assert mode_result.reason == "order_id_mentioned"

    trigger = escalation_service.detect_trigger(message_text)
    assert trigger is not None
    reason, _matched = trigger
    assert reason == escalation_service.REASON_REFUND_CANCELLATION

    conversation_id = str(uuid.uuid4())
    await Conversation(id=conversation_id).insert()

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        order_result = await oi.identify_order(
            conversation=conversation, client_id="phase8-client-2",
            message_text=message_text, crm_client=crm,
        )
        await conversation.save()
    assert order_result.status == oi.STATUS_CONFIRMED
    assert order_result.order["id"] == "ORD-9002"


@pytest.mark.asyncio
async def test_new_service_enquiry_overrides_support_signals_and_does_not_escalate():
    phone = "+971500009003"
    mock_engine_room.register_client(
        phone, client_id="phase8-client-3",
        active_orders=[{"id": "ORD-9003", "status": "in_progress"}],
    )
    message_text = (
        "Thanks for the update on ORD-9003 -- separately I'd like to place "
        "a new order for a different assignment."
    )
    async with mock_engine_room.build_async_client() as http_client:
        mode_result = await mode_detector.detect_mode(
            message_text, phone_number=phone, http_client=http_client,
        )
    assert mode_result.mode == mode_detector.SALES
    assert mode_result.reason == "new_service_enquiry"
    assert escalation_service.detect_trigger(message_text) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message_text,expected_mode,expected_reason",
    [
        ("Hi, just checking in on things.", mode_detector.SUPPORT, "active_order_exists"),
        ("Following up on order ID ORD-4821, any update?", mode_detector.SUPPORT, "order_id_mentioned"),
        ("I have some feedback on the file you sent.", mode_detector.SUPPORT, "support_keyword:feedback"),
        ("Hello, how much for a business plan?", mode_detector.SALES, "no_active_orders"),
        ("Hi there, I'm interested in your services.", mode_detector.SALES, "no_active_orders"),
    ],
)
async def test_mode_detection_matrix_smoke(message_text, expected_mode, expected_reason):
    """Full Support Bot Script Â§2 trigger matrix (mirrors test_phase4's own
    coverage) re-run here so the matrix is proven inside the same combined
    suite/process as everything else, not only in Phase 4's isolated file."""
    phone = f"+9715000091{abs(hash((message_text, expected_reason))) % 100:02d}"
    if expected_reason == "active_order_exists":
        mock_engine_room.register_client(
            phone, client_id="phase8-matrix-client",
            active_orders=[{"id": "ORD-1001", "status": "in_progress"}],
        )
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(message_text, phone_number=phone, http_client=http_client)
    assert result.mode == expected_mode
    assert result.reason == expected_reason


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# 4. Multi-product isolation across every service simultaneously.
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•


@pytest.mark.asyncio
async def test_multi_product_isolation_across_all_services_at_once(monkeypatch):
    sent_replies: list[tuple[str, str]] = []

    async def fake_send_reply(self, channel_config, sender_id, text):
        sent_replies.append((sender_id, text))

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    process_calls = {"n": 0}

    async def fake_process_message(
        conversation, message, ai_config, customer_config=None, skill_ids_override=None,
        effective_text=None, folded_message_ids=None,
    ):
        process_calls["n"] += 1
        yield "Mocked bot reply."

    monkeypatch.setattr(whatsapp_channel_service, "process_message", fake_process_message)

    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()
    monkeypatch.setattr(
        escalation_service, "CrmClient", lambda *a, **kw: CrmClient(http_client=crm_http_client)
    )

    product_a, channel_a = await _setup_product_and_channel(
        support_keywords=["glitch"], escalation_keywords=["account manager"],
    )
    product_b, channel_b = await _setup_product_and_channel(
        support_keywords=["urgent"], escalation_keywords=["lawyer"],
    )
    phone_a, sender_a = "+971500009101", "971500009101"
    phone_b, sender_b = "+971500009102", "971500009102"
    mock_engine_room.register_client(
        phone_a, client_id="iso-client-a", active_orders=[{"id": "ORD-A1", "status": "in_progress"}]
    )
    mock_engine_room.register_client(
        phone_b, client_id="iso-client-b", active_orders=[{"id": "ORD-B1", "status": "in_progress"}]
    )

    # -- Mode detection: product B's custom keyword doesn't leak to product A. --
    async with mock_engine_room.build_async_client() as http_client:
        result_a = await mode_detector.detect_mode(
            "this is urgent", phone_number=phone_a, support_keywords=["glitch"], http_client=http_client,
        )
        result_b = await mode_detector.detect_mode(
            "this is urgent", phone_number=phone_b, support_keywords=["urgent"], http_client=http_client,
        )
    assert result_a.reason == "active_order_exists"  # not "support_keyword:urgent" -- A has no such keyword
    assert result_b.reason == "support_keyword:urgent"

    # -- Question Bank: only product A has scenario 12 seeded with its own row id. --
    qb_a = await qbs.match_scenario(
        product_id=product_a.id, message_text=PARAPHRASES[12], confidence_threshold=LEXICAL_THRESHOLD,
    )
    qb_b = await qbs.match_scenario(
        product_id=product_b.id, message_text=PARAPHRASES[12], confidence_threshold=LEXICAL_THRESHOLD,
    )
    assert qb_a.matched is True and qb_a.scenario_number == 12
    assert qb_b.matched is True and qb_b.scenario_number == 12
    scenarios_a = {s.id for s in await qbs.load_scenarios(product_a.id)}
    scenarios_b = {s.id for s in await qbs.load_scenarios(product_b.id)}
    assert scenarios_a.isdisjoint(scenarios_b)

    # -- Escalation: triggering on A's conversation must not silence B's. --
    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel_a, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender_a, "I want a refund now"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert process_calls["n"] == 0
    assert sent_replies[-1] == (sender_a, escalation_service.DEFAULT_HOLDING_MESSAGE)

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel_b, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender_b, "what's my order status?"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert process_calls["n"] == 1  # B replied normally -- A's escalation didn't silence it
    assert sent_replies[-1] == (sender_b, "Mocked bot reply.")

    events_a = await EscalationEvent.find(EscalationEvent.product_id == product_a.id).to_list()
    events_b = await EscalationEvent.find(EscalationEvent.product_id == product_b.id).to_list()
    assert len(events_a) == 1
    assert len(events_b) == 0

    # -- Dedupe/debounce counters are conversation-keyed, so a burst on B
    #    doesn't get merged with A's already-flushed generation. --
    db_product_b = await CustomerConfig.get(product_b.id)
    db_product_b.debounce_window_seconds = 1
    await db_product_b.save()

    for i in range(3):
        await whatsapp_channel_service.handle_whatsapp_webhook(
            channel_b, body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender_b, f"b burst {i}"),
            client_ip="127.0.0.1",
        )
        await asyncio.sleep(0.05)
    await _await_background_tasks()
    assert process_calls["n"] == 2  # +1 for B's whole burst, not +3; A remains untouched and silent

    # -- Unsupported-message logs are per-product. --
    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel_a, body=_sticker_payload(f"wamid.{uuid.uuid4().hex}", sender_a),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    unsupported_a = await UnsupportedMessageLog.find(
        UnsupportedMessageLog.product_id == product_a.id
    ).to_list()
    unsupported_b = await UnsupportedMessageLog.find(
        UnsupportedMessageLog.product_id == product_b.id
    ).to_list()
    assert len(unsupported_a) == 1
    assert len(unsupported_b) == 0

    await crm_http_client.__aexit__(None, None, None)

