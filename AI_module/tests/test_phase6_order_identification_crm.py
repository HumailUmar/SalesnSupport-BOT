"""Phase 6 — Order Identification + CRM Bridge Client.

Covers PROMPTS.md's Phase 6 Test Prompt: mock a client with
one active order and assert the flow proceeds without asking; mock a
client with three active orders and assert the bot asks for the Order ID,
then correctly scopes all subsequent actions to the one confirmed; assert
every ``crm_client.py`` method has a passing test against the mock Engine
Room server responses.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import order_identifier as oi
from app.services.crm_client import CrmClient, CrmClientError
from tests.mocks import engine_room as mock_engine_room


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _make_conversation() -> str:
    conversation = Conversation(id=str(uuid.uuid4()))
    await conversation.insert()
    return conversation.id


# ─── Order Identification (Support Bot Script §3) ───────────────────


@pytest.mark.asyncio
async def test_single_active_order_proceeds_automatically():
    conversation_id = await _make_conversation()
    mock_engine_room.register_client(
        "+971500001001",
        client_id="client-solo",
        active_orders=[{"id": "ORD-5001", "status": "in_progress", "task": "Dissertation"}],
    )
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await oi.identify_order(
            conversation=conversation,
            client_id="client-solo",
            message_text="Hi, just checking on my order.",
            crm_client=crm,
        )
        await conversation.save()

    assert result.status == oi.STATUS_CONFIRMED
    assert result.order["id"] == "ORD-5001"

    # Persisted — a later call needs no CRM round trip and stays scoped to
    # the same order (passing crm_client=None would raise if it were reached).
    conversation2 = await Conversation.get(conversation_id)
    result2 = await oi.identify_order(
        conversation=conversation2,
        client_id="client-solo",
        message_text="Anything new?",
        crm_client=None,
    )
    assert result2.status == oi.STATUS_CONFIRMED
    assert result2.order["id"] == "ORD-5001"


@pytest.mark.asyncio
async def test_multiple_orders_asks_then_confirms_and_scopes_future_calls():
    conversation_id = await _make_conversation()
    mock_engine_room.register_client(
        "+971500001002",
        client_id="client-multi",
        active_orders=[
            {"id": "ORD-6001", "status": "in_progress", "task": "Essay"},
            {"id": "ORD-6002", "status": "delivered", "task": "Report"},
            {"id": "ORD-6003", "status": "in_progress", "task": "Thesis"},
        ],
    )
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)

        conversation = await Conversation.get(conversation_id)
        first = await oi.identify_order(
            conversation=conversation,
            client_id="client-multi",
            message_text="Any update on my work?",
            crm_client=crm,
        )
        await conversation.save()
        assert first.status == oi.STATUS_ASK_ORDER_ID
        assert first.message == oi.ASK_ORDER_ID_MESSAGE

        conversation = await Conversation.get(conversation_id)
        second = await oi.identify_order(
            conversation=conversation,
            client_id="client-multi",
            message_text="It's order ORD-6002, please check.",
            crm_client=crm,
        )
        await conversation.save()

    assert second.status == oi.STATUS_CONFIRMED
    assert second.order["id"] == "ORD-6002"

    # Subsequent turn in the same conversation stays scoped to the
    # confirmed order — no re-asking, no CRM call needed.
    conversation = await Conversation.get(conversation_id)
    third = await oi.identify_order(
        conversation=conversation,
        client_id="client-multi",
        message_text="What's the delivery date?",
        crm_client=None,
    )
    assert third.status == oi.STATUS_CONFIRMED
    assert third.order["id"] == "ORD-6002"


@pytest.mark.asyncio
async def test_client_does_not_know_order_id_lists_up_to_five():
    conversation_id = await _make_conversation()
    orders = [
        {"id": f"ORD-700{i}", "status": "in_progress", "task": f"Task {i}"} for i in range(1, 4)
    ]
    mock_engine_room.register_client("+971500001003", client_id="client-dontknow", active_orders=orders)
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await oi.identify_order(
            conversation=conversation,
            client_id="client-dontknow",
            message_text="I honestly don't know my Order ID.",
            crm_client=crm,
        )

    assert result.status == oi.STATUS_ASK_WHICH_ORDER
    assert "3 active orders" in result.message
    for order in orders:
        assert order["id"] in result.message


@pytest.mark.asyncio
async def test_more_than_five_orders_always_asks_for_order_id_directly():
    conversation_id = await _make_conversation()
    orders = [{"id": f"ORD-800{i}", "status": "in_progress"} for i in range(1, 8)]
    mock_engine_room.register_client("+971500001004", client_id="client-many", active_orders=orders)
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await oi.identify_order(
            conversation=conversation,
            client_id="client-many",
            message_text="I don't know which order you mean.",
            crm_client=crm,
        )

    # Script: "Do not show more than 5 orders at once — if client has more,
    # ask for Order ID directly," even in the "doesn't know" branch.
    assert result.status == oi.STATUS_ASK_ORDER_ID


@pytest.mark.asyncio
async def test_no_active_orders_returns_no_active_orders_status():
    conversation_id = await _make_conversation()
    mock_engine_room.register_client("+971500001005", client_id="client-none", active_orders=[])
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await oi.identify_order(
            conversation=conversation,
            client_id="client-none",
            message_text="Any update?",
            crm_client=crm,
        )

    assert result.status == oi.STATUS_NO_ACTIVE_ORDERS


def test_match_order_id_digit_sequence_does_not_false_positive_on_substring():
    orders = [{"id": "ORD-1001"}, {"id": "ORD-10010"}]
    assert oi._match_order_id("1001", orders)["id"] == "ORD-1001"
    assert oi._match_order_id("10010", orders)["id"] == "ORD-10010"
    assert oi._match_order_id("9999", orders) is None
    assert oi._match_order_id(None, orders) is None


def test_mentions_dont_know_order_id():
    assert oi.mentions_dont_know_order_id("Sorry I don't know my order id")
    assert oi.mentions_dont_know_order_id("not sure which one you mean")
    assert not oi.mentions_dont_know_order_id("It's ORD-4821")


# ─── CrmClient — every ARCHITECTURE.md §3.1 endpoint against the mock ──


@pytest.mark.asyncio
async def test_crm_client_find_client():
    mock_engine_room.register_client(
        "+971500002001", client_id="client-x", active_orders=[{"id": "ORD-1", "status": "in_progress"}]
    )
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        result = await crm.find_client("+971500002001")
    assert result["client_id"] == "client-x"


@pytest.mark.asyncio
async def test_crm_client_create_client():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        result = await crm.create_client(
            name="Jane Doe", phone="+971500002002", nationality="AE", university="Sample U", degree="BSc"
        )
    assert result["client_id"]


@pytest.mark.asyncio
async def test_crm_client_get_orders():
    mock_engine_room.register_orders("client-y", [{"id": "ORD-2", "status": "in_progress"}])
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        orders = await crm.get_orders("client-y")
    assert orders == [{"id": "ORD-2", "status": "in_progress"}]


@pytest.mark.asyncio
async def test_crm_client_create_order():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        result = await crm.create_order(client_id="client-z", task="Essay", price=250.0, product_id="prod-1")
    assert result["order_id"].startswith("ORD-")


@pytest.mark.asyncio
async def test_crm_client_add_order_comment_and_update_status():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        created = await crm.create_order(client_id="client-w", task="Report", price=100.0, product_id="prod-1")
        order_id = created["order_id"]

        comment_result = await crm.add_order_comment(order_id, text="Client requested revision")
        assert comment_result["ok"] is True

        status_result = await crm.update_order_status(order_id, status="feedback", reason="client shared comments")
        assert status_result["ok"] is True


@pytest.mark.asyncio
async def test_crm_client_add_order_comment_unknown_order_raises():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        with pytest.raises(CrmClientError):
            await crm.add_order_comment("ORD-DOES-NOT-EXIST", text="hi")


@pytest.mark.asyncio
async def test_crm_client_get_pricing_quote():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        quote = await crm.get_pricing_quote(
            product_id="prod-1", university="NYU", degree="BSc", task="Essay", nationality="US"
        )
    assert "fixed_cost" in quote and "break_even" in quote


@pytest.mark.asyncio
async def test_crm_client_advance_negotiation():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        result = await crm.advance_negotiation(conversation_id="conv-1", current_stage=3)
    assert result["next_stage"] == 4
    assert "script_text" in result


@pytest.mark.asyncio
async def test_crm_client_create_instalment_plan():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        result = await crm.create_instalment_plan(
            order_id="ORD-INST-1", plan_type="50_50", schedule=[{"amount": 50, "due": "2026-08-01"}]
        )
    assert result["ok"] is True


@pytest.mark.asyncio
async def test_crm_client_trigger_and_release_escalation():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        triggered = await crm.trigger_escalation(conversation_id="conv-1", reason="Payment dispute")
        assert triggered["escalation_id"]

        released = await crm.release_escalation(escalation_id=triggered["escalation_id"])
        assert released["ok"] is True


@pytest.mark.asyncio
async def test_crm_client_release_unknown_escalation_raises():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        with pytest.raises(CrmClientError):
            await crm.release_escalation(escalation_id="esc-does-not-exist")


# ─── Fail-open (reads) vs. raise (writes/pricing) policy ────────────


@pytest.mark.asyncio
async def test_find_client_fails_open_on_crm_outage():
    crm = CrmClient(base_url="http://127.0.0.1:1")
    result = await crm.find_client("+971500009999")
    assert result == {}


@pytest.mark.asyncio
async def test_get_orders_fails_open_on_crm_error():
    mock_engine_room.register_orders("client-flaky", [{"id": "ORD-9", "status": "in_progress"}])
    mock_engine_room.fail_next_orders_lookup("client-flaky")
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        orders = await crm.get_orders("client-flaky")
    assert orders == []


@pytest.mark.asyncio
async def test_create_order_raises_on_crm_outage_rather_than_silently_succeeding():
    crm = CrmClient(base_url="http://127.0.0.1:1")
    with pytest.raises(CrmClientError):
        await crm.create_order(client_id="client-1", task="Essay", price=100.0, product_id="prod-1")


@pytest.mark.asyncio
async def test_mode_detector_find_client_still_works_after_crm_client_refactor():
    from app.services import mode_detector

    mock_engine_room.register_client("+971500003001", client_id="client-refactor-check", active_orders=[])
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.find_client("+971500003001", http_client=http_client)
    assert result["client_id"] == "client-refactor-check"
