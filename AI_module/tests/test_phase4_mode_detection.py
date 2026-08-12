"""Phase 4 — Mode Detection (Sales vs. Support).

Covers PROMPTS.md's Phase 4 Test Prompt: feed the mode
detector a scripted sequence of messages covering every trigger in Support
Bot Script Section 2 (existing order, Order ID mention, support keyword,
new client, new-service enquiry while active orders exist) and assert the
detected mode matches the expected mode for each, against the mock Engine
Room server (``tests/mocks/engine_room.py``).
"""

from __future__ import annotations

import pytest

from app.services import mode_detector
from tests.mocks import engine_room as mock_engine_room


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


# ─── Section 2 scripted sequence, run against the mock server ──


@pytest.mark.asyncio
async def test_existing_active_order_defaults_to_support():
    mock_engine_room.register_client(
        "+971500000001",
        client_id="client-1",
        active_orders=[{"id": "ORD-1001", "status": "in_progress"}],
    )
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "Hi, just checking in on things.",
            phone_number="+971500000001",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SUPPORT
    assert result.reason == "active_order_exists"
    assert result.client_id == "client-1"
    assert result.active_orders


@pytest.mark.asyncio
async def test_order_id_mention_forces_support():
    # No CRM record at all (unknown number) — the Order ID mention alone
    # must still route to support per Support Bot Script §2.
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "Following up on order ID ORD-4821, any update?",
            phone_number="+971500000099",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SUPPORT
    assert result.reason == "order_id_mentioned"
    assert result.order_id_mentioned == "ORD-4821"


@pytest.mark.asyncio
async def test_support_keyword_forces_support():
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "I have some feedback on the file you sent.",
            phone_number="+971500000098",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SUPPORT
    assert result.reason == "support_keyword:feedback"


@pytest.mark.asyncio
async def test_new_client_with_no_orders_defaults_to_sales():
    mock_engine_room.register_client(
        "+971500000002", client_id="client-2", is_recurring=False, active_orders=[]
    )
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "Hello, how much for a business plan?",
            phone_number="+971500000002",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SALES
    assert result.reason == "no_active_orders"
    assert result.client_id == "client-2"


@pytest.mark.asyncio
async def test_unknown_phone_number_defaults_to_sales():
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "Hi there, I'm interested in your services.",
            phone_number="+971500000097",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SALES
    assert result.reason == "no_active_orders"
    assert result.client_id is None


@pytest.mark.asyncio
async def test_new_service_enquiry_overrides_active_orders():
    mock_engine_room.register_client(
        "+971500000003",
        client_id="client-3",
        active_orders=[{"id": "ORD-2002", "status": "in_progress"}],
    )
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "Separately, I'd like to place an order for a new assignment.",
            phone_number="+971500000003",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SALES
    assert result.reason == "new_service_enquiry"
    # Existing orders are still surfaced so support stays available for them.
    assert result.active_orders


@pytest.mark.asyncio
async def test_new_service_enquiry_beats_order_id_and_keyword_too():
    """New-service enquiry wins even if the same message also contains a
    support trigger — Support Bot Script §2's stated priority order."""
    mock_engine_room.register_client(
        "+971500000004",
        client_id="client-4",
        active_orders=[{"id": "ORD-3003", "status": "in_progress"}],
    )
    async with mock_engine_room.build_async_client() as http_client:
        result = await mode_detector.detect_mode(
            "Thanks for the feedback fix on order ID ORD-3003 — separately "
            "I want to order a new assignment as well.",
            phone_number="+971500000004",
            http_client=http_client,
        )
    assert result.mode == mode_detector.SALES
    assert result.reason == "new_service_enquiry"


# ─── Per-product support keyword override ──────────────────────


@pytest.mark.asyncio
async def test_product_specific_support_keywords_override_defaults():
    async with mock_engine_room.build_async_client() as http_client:
        # "urgent" isn't in the default keyword list.
        no_match = await mode_detector.detect_mode(
            "This is urgent, please help.",
            phone_number="+971500000096",
            http_client=http_client,
        )
        assert no_match.mode == mode_detector.SALES

        match = await mode_detector.detect_mode(
            "This is urgent, please help.",
            phone_number="+971500000096",
            support_keywords=["urgent", "asap"],
            http_client=http_client,
        )
    assert match.mode == mode_detector.SUPPORT
    assert match.reason == "support_keyword:urgent"


# ─── CRM outage fails open to the safe default ─────────────────


@pytest.mark.asyncio
async def test_crm_lookup_failure_fails_open_to_sales_default():
    # Point at a base_url nothing is listening on — the real network path,
    # not the mock ASGI transport — to exercise the try/except in find_client.
    result = await mode_detector.detect_mode(
        "Just saying hello.",
        phone_number="+971500000095",
        base_url="http://127.0.0.1:1",
    )
    assert result.mode == mode_detector.SALES
    assert result.reason == "no_active_orders"
    assert result.active_orders == []


# ─── Pure-function unit coverage ────────────────────────────────


def test_extract_order_id_variants():
    assert mode_detector.extract_order_id("My order ID is ORD-4821, please check") == "ORD-4821"
    assert mode_detector.extract_order_id("order 4821 status please") == "4821"
    assert mode_detector.extract_order_id("ref #4821-A when you can") == "4821-A"
    assert mode_detector.extract_order_id("I'd like to order a new dissertation") is None
    assert mode_detector.extract_order_id("") is None


def test_mentions_new_service():
    assert mode_detector.mentions_new_service("I need a new assignment please")
    assert mode_detector.mentions_new_service("Can I place an order for something else")
    assert not mode_detector.mentions_new_service("What's the status of my order")


def test_mentions_support_keyword_default_and_custom():
    assert mode_detector.mentions_support_keyword("There was a delivery issue") == "delivery"
    assert mode_detector.mentions_support_keyword("Everything is great, thanks") is None
    assert (
        mode_detector.mentions_support_keyword("urgent please", keywords=["urgent"])
        == "urgent"
    )
