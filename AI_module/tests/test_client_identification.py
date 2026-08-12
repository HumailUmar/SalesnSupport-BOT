"""O1 — DSS Sales Bot Script S1 "Client Types — New vs Recurring".

"The agent must identify whether a client is new or recurring before quoting
any price. The pricing approach is different for each."

The identification ladder, in the script's own order:
  1. Phone number — checked automatically when the client messages
  2. CRM login — if the client is logged into the mobile app
  3. Order ID — the client provides it if the above do not match
...and if no record is found at all, the bot asks.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import support_pipeline
from tests.conftest import _make_user
from tests.mocks import engine_room as mock_engine_room


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    client = mock_engine_room.build_async_client()
    original_init = support_pipeline.CrmClient.__init__

    def _patched_init(self, **kwargs):
        kwargs.setdefault("http_client", client)
        original_init(self, **kwargs)

    monkeypatch.setattr(support_pipeline.CrmClient, "__init__", _patched_init)
    yield client
    await client.aclose()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"client-id-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="DSS", user_id=user.id, enabled=True, **overrides)
    await product.insert()
    return product


async def _conversation(product: CustomerConfig, **fields) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=product.id, status="ACTIVE", **fields
    )
    await conversation.insert()
    return conversation.id


async def _say(conversation_id: str, product: CustomerConfig, text: str):
    message = Message(conversation_id=conversation_id, role="USER", content=text)
    await message.insert()
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    return result


# ─── Step 1: the phone number, checked automatically ────────────────────


@pytest.mark.asyncio
async def test_a_known_recurring_client_is_identified_from_their_number(_crm_double):
    """"Phone number — checked automatically when client messages." No
    question is asked, and the client is never treated as new."""
    mock_engine_room.register_client(
        "971500000111", client_id="crm-recur-1", is_recurring=True, active_orders=[]
    )
    product = await _seed_product()
    conversation_id = await _conversation(product, client_id="971500000111")

    await _say(conversation_id, product, "I need help with an assignment")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "recurring"
    assert conversation.client_type_asked is False  # never had to ask


@pytest.mark.asyncio
async def test_a_recurring_client_is_never_downgraded_by_a_later_crm_miss(_crm_double):
    """A transient lookup failure must not silently re-classify a known
    returning client as new and re-open the whole intake flow."""
    product = await _seed_product()
    conversation_id = await _conversation(product, client_type="recurring")

    support_pipeline._ensure_client_type(await Conversation.get(conversation_id), None)
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "recurring"


def test_a_known_but_orderless_client_counts_as_new():
    """A CRM record with no orders is identified but still NEW for pricing
    ("quote from pricing table"), so the S1 question is unnecessary."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    support_pipeline._ensure_client_type(
        conversation, {"client_id": "crm-1", "is_recurring": False}
    )
    assert conversation.client_type == "new"


def test_an_empty_lookup_leaves_the_type_undecided():
    """Nothing known yet -> the conversational ladder (step 3 / the question)
    has to resolve it; guessing here would skip the script's own step."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    support_pipeline._ensure_client_type(conversation, None)
    assert conversation.client_type is None


# ─── Step 3 + "If No Record Found" ──────────────────────────────────────


@pytest.mark.asyncio
async def test_no_record_asks_the_scripted_question_before_any_price(_crm_double):
    product = await _seed_product()
    conversation_id = await _conversation(product)

    result = await _say(conversation_id, product, "how much for an essay?")

    assert result is not None
    assert result.verbatim_reply == support_pipeline.CLIENT_TYPE_QUESTION
    conversation = await Conversation.get(conversation_id)
    assert conversation.last_quoted_price is None


@pytest.mark.asyncio
async def test_yes_with_no_record_says_so_and_continues_as_new(_crm_double):
    """"If yes" used to reply with a bare "share your Order ID" and stop. The
    number they are messaging from already links to their CRM record, so the
    bot looks it up instead -- and when there is genuinely nothing there, says
    so plainly and falls back to the script's own "If No Record Found ->
    treat as new client"."""
    product = await _seed_product()
    conversation_id = await _conversation(product)
    await _say(conversation_id, product, "how much for an essay?")

    result = await _say(conversation_id, product, "yes")

    assert result.verbatim_reply == support_pipeline.NO_PRIOR_ORDERS_MESSAGE
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "new"
    assert conversation.pending_prior_order_lookup is False


@pytest.mark.asyncio
async def test_yes_with_one_order_proceeds_with_that_order(_crm_double):
    """Support Bot Script §3 step 2 -- one active order, proceed automatically,
    but name it so the client can correct us."""
    phone = f"+9715{uuid.uuid4().int % 100000000:08d}"
    mock_engine_room.register_client(
        phone,
        client_id="crm-single",
        is_recurring=False,
        active_orders=[{"id": "ORD-7001", "task": "Marketing Report", "status": "in_progress"}],
    )
    product = await _seed_product()
    conversation_id = await _conversation(product, client_id=phone)
    await _say(conversation_id, product, "how much for an essay?")

    result = await _say(conversation_id, product, "yes")

    assert "ORD-7001" in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.order_id == "ORD-7001"
    # One order needs no disambiguation, so nothing is left pending.
    assert conversation.pending_prior_order_lookup is False


@pytest.mark.asyncio
async def test_yes_with_several_orders_lists_them_and_asks_which(_crm_double):
    """§3 steps 3/4 -- we have the list in hand, so show it rather than
    demanding an Order ID first."""
    phone = f"+9715{uuid.uuid4().int % 100000000:08d}"
    mock_engine_room.register_client(
        phone,
        client_id="crm-multi",
        is_recurring=False,
        active_orders=[
            {"id": "ORD-7001", "task": "Marketing Report", "status": "in_progress"},
            {"id": "ORD-7002", "task": "Finance Essay", "status": "delivered"},
        ],
    )
    product = await _seed_product()
    conversation_id = await _conversation(product, client_id=phone)
    await _say(conversation_id, product, "how much for an essay?")

    result = await _say(conversation_id, product, "yes")

    assert "ORD-7001" in result.verbatim_reply
    assert "ORD-7002" in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_prior_order_lookup is True
    assert conversation.order_id is None


@pytest.mark.asyncio
async def test_selecting_one_of_the_listed_orders_confirms_it(_crm_double):
    """The reply is a support-mode order selection even though the question
    came from the sales funnel -- `route_message` forces support so §3's
    existing ladder resolves it."""
    phone = f"+9715{uuid.uuid4().int % 100000000:08d}"
    mock_engine_room.register_client(
        phone,
        client_id="crm-multi-2",
        is_recurring=False,
        active_orders=[
            {"id": "ORD-7001", "task": "Marketing Report", "status": "in_progress"},
            {"id": "ORD-7002", "task": "Finance Essay", "status": "delivered"},
        ],
    )
    product = await _seed_product()
    conversation_id = await _conversation(product, client_id=phone)
    await _say(conversation_id, product, "how much for an essay?")
    await _say(conversation_id, product, "yes")

    await _say(conversation_id, product, "ORD-7002")

    conversation = await Conversation.get(conversation_id)
    assert conversation.order_id == "ORD-7002"
    assert conversation.pending_prior_order_lookup is False


@pytest.mark.asyncio
async def test_a_new_task_mid_selection_returns_to_sales(_crm_double):
    """§2: "new service enquiry takes priority over support mode, even if the
    client has existing orders" -- which applies just as much to a client who
    has moved on mid-selection. Trapping them in the order picker is the dead
    end this whole branch exists to remove."""
    phone = f"+9715{uuid.uuid4().int % 100000000:08d}"
    mock_engine_room.register_client(
        phone,
        client_id="crm-multi-3",
        is_recurring=False,
        active_orders=[
            {"id": "ORD-7001", "task": "Marketing Report", "status": "in_progress"},
            {"id": "ORD-7002", "task": "Finance Essay", "status": "delivered"},
        ],
    )
    product = await _seed_product()
    conversation_id = await _conversation(product, client_id=phone)
    await _say(conversation_id, product, "how much for an essay?")
    await _say(conversation_id, product, "yes")

    await _say(conversation_id, product, "actually I need a new marketing assignment")

    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_prior_order_lookup is False
    assert conversation.order_id is None


@pytest.mark.asyncio
async def test_no_answer_at_all_proceeds_as_new(_crm_double):
    """The script's own fallback is "treat as new client", and §1's "do not
    insist" applies -- a client who ignores the question and carries on must
    not be asked again."""
    product = await _seed_product()
    conversation_id = await _conversation(product)
    await _say(conversation_id, product, "how much for an essay?")

    await _say(conversation_id, product, "it's for my marketing module")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "new"


@pytest.mark.asyncio
async def test_the_question_is_asked_at_most_once(_crm_double):
    product = await _seed_product()
    conversation_id = await _conversation(product)

    first = await _say(conversation_id, product, "how much for an essay?")
    assert first.verbatim_reply == support_pipeline.CLIENT_TYPE_QUESTION

    for _ in range(3):
        again = await _say(conversation_id, product, "hmm")
        assert (again.verbatim_reply if again else "") != support_pipeline.CLIENT_TYPE_QUESTION


@pytest.mark.asyncio
async def test_mentioning_an_existing_order_answers_the_question_unasked(_crm_double):
    """A message that already names an order makes the client demonstrably
    recurring -- asking would be the "never ask twice" violation."""
    product = await _seed_product()
    conversation_id = await _conversation(product)

    await _say(conversation_id, product, "my order ORD-1001 needs another assignment")

    conversation = await Conversation.get(conversation_id)
    assert conversation.client_type == "recurring"
    assert conversation.client_type_asked is False


@pytest.mark.parametrize(
    "reply,expected",
    [
        ("yes", "yes"), ("Yeah", "yes"), ("i have", "yes"), ("yes before", "yes"),
        ("no", "no"), ("nope", "no"), ("first time", "no"), ("not yet", "no"),
        ("i need an essay on marketing", None),
        ("what do you mean?", None),
    ],
)
def test_prior_order_answer_detection(reply, expected):
    """Whole-message membership: a substring check would read "no problem, I
    ordered last month" as a "no"."""
    assert support_pipeline._detect_prior_order_answer(reply) == expected


# ─── S1 pricing consequence: a recurring client skips intake ────────────


@pytest.mark.asyncio
async def test_recurring_clients_skip_information_gathering(_crm_double):
    """S1: "Quote from pricing table immediately — no need to ask." Re-asking
    a returning client for their university is the exact "never asks for the
    same information twice" violation the BRD calls out."""
    from app.services import sales_intake

    product = await _seed_product()
    conversation_id = await _conversation(
        product, client_type="recurring", confirmed_deadline="24/07/2026"
    )

    result = await _say(conversation_id, product, "how much for an essay?")

    assert result is not None
    for question in (
        sales_intake.QUESTION_NAME_AND_REFERRAL,
        sales_intake.QUESTION_UNIVERSITY,
        sales_intake.QUESTION_DEGREE,
        sales_intake.QUESTION_NATIONALITY,
    ):
        assert result.verbatim_reply != question
