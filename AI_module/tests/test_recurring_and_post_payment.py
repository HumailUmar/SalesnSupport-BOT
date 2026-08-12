"""The recurring-client and post-payment features (`B2`, `B8`, `G3`, `G11`,
`C15`) — the half of the DSS script that was deferred until the Engine Room
contract existed.

Each of these closes a place where the bot either asked for something it
already knew, or dropped something it had been told.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.services import order_fulfillment_service, support_pipeline
from app.services.crm_client import CrmClient
from tests.conftest import _make_user, satisfied_intake_fields
from tests.mocks import engine_room as mock_engine_room


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"recurring-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Recurring Product", user_id=user.id, enabled=True, **overrides
    )
    await product.insert()
    return product


def _conversation(**kwargs) -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE", **kwargs)


# ─── `G3`: the order carries everything the sale collected ────────────────


def test_the_order_carries_every_fact_the_conversation_collected():
    """The order used to be created from task + price + deadline alone, so
    every profile answer the client gave was captured and then thrown away at
    the one moment it becomes a permanent record. The team fulfilling it
    could not see which university it was even for."""
    conversation = _conversation(
        client_name="Sara",
        referral_source="a friend",
        client_university="University of Leicester",
        client_degree="BSc",
        client_nationality="Emirati",
        client_region="UAE",
        client_type="new",
        vat_amount=60.0,
        transaction_fee_amount=48.0,
        gross_amount=1308.0,
        payment_method="stripe",
        payment_plan="full",
    )

    details = order_fulfillment_service.collect_sales_details(conversation)

    assert details["client_name"] == "Sara"
    assert details["referral_source"] == "a friend"
    assert details["university"] == "University of Leicester"
    assert details["degree"] == "BSc"
    assert details["nationality"] == "Emirati"
    assert details["gross_amount"] == 1308.0
    assert details["payment_method"] == "stripe"


def test_facts_the_conversation_never_learned_are_omitted_not_nulled():
    """A conversation that never learned a field must not overwrite what the
    CRM already knows about that client with a null."""
    conversation = _conversation(client_name="Sara")

    details = order_fulfillment_service.collect_sales_details(conversation)

    assert details == {"client_name": "Sara"}
    assert "university" not in details


# ─── `B2`: an app-authenticated client is never asked who they are ────────


@pytest.mark.asyncio
async def test_an_app_authenticated_client_is_identified_without_being_asked():
    """S1 step 2. The app already authenticated them, so identity is settled
    -- asking "have you placed an order with us before?" of someone who is
    signed in is the "never asks the same information twice" violation the
    BRD calls out."""
    mock_engine_room.register_client(
        "15550009999",
        client_id="crm-app-user",
        is_recurring=True,
        active_orders=[{"id": "ORD-1", "status": "in_progress", "task": "Essay"}],
    )
    conversation = _conversation(authenticated_client_id="crm-app-user")

    async with mock_engine_room.build_async_client() as http:
        await support_pipeline._resolve_authenticated_identity(
            conversation, crm_client=CrmClient(http_client=http)
        )

    assert conversation.client_type == "recurring"
    assert conversation.crm_client_id == "crm-app-user"
    # The S1 fallback question must never be asked of them.
    assert conversation.client_type_asked is True


@pytest.mark.asyncio
async def test_an_authenticated_client_with_no_orders_is_identified_but_new():
    """Being logged in proves WHO they are, not that they have bought before
    -- exactly the distinction S1 draws."""
    conversation = _conversation(authenticated_client_id="crm-brand-new")

    async with mock_engine_room.build_async_client() as http:
        await support_pipeline._resolve_authenticated_identity(
            conversation, crm_client=CrmClient(http_client=http)
        )

    assert conversation.client_type == "new"


@pytest.mark.asyncio
async def test_a_known_client_type_is_never_re_resolved():
    """Cheap guard: once the type is settled, this must not spend a CRM round
    trip on every subsequent turn."""
    conversation = _conversation(
        authenticated_client_id="crm-app-user", client_type="recurring"
    )

    async with mock_engine_room.build_async_client() as http:
        await support_pipeline._resolve_authenticated_identity(
            conversation, crm_client=CrmClient(http_client=http)
        )

    assert conversation.client_type == "recurring"


# ─── `B8`/`G11`: a recurring client is quoted, not interviewed ────────────


@pytest.mark.asyncio
async def test_a_new_client_never_triggers_the_next_due_lookup():
    """There is no schedule to read for someone who has never ordered."""
    product = await _seed_product()
    conversation = _conversation(
        product_id=product.id, crm_client_id="c1",
        **{**satisfied_intake_fields(), "client_type": "new"},
    )

    async with mock_engine_room.build_async_client() as http:
        result = await support_pipeline._handle_recurring_next_due(
            conversation, "I need an assignment",
            customer_config=product, crm_client=CrmClient(http_client=http),
        )

    assert result is None
    assert conversation.next_due_lookup_done is False


@pytest.mark.asyncio
async def test_a_recurring_client_who_named_their_own_task_is_not_overridden():
    """The schedule's guess must never beat what the client actually said."""
    product = await _seed_product()
    conversation = _conversation(
        product_id=product.id, crm_client_id="c1",
        pending_order_task="Marketing Assignment",
        **{**satisfied_intake_fields(), "client_type": "recurring"},
    )

    async with mock_engine_room.build_async_client() as http:
        result = await support_pipeline._handle_recurring_next_due(
            conversation, "I need a marketing assignment",
            customer_config=product, crm_client=CrmClient(http_client=http),
        )

    assert result is None
    assert conversation.pending_order_task == "Marketing Assignment"


@pytest.mark.asyncio
async def test_the_next_due_lookup_is_attempted_at_most_once():
    """An empty schedule must not re-query Engine Room on every turn for the
    rest of the conversation."""
    product = await _seed_product()
    conversation = _conversation(
        product_id=product.id, crm_client_id="c1",
        **{**satisfied_intake_fields(), "client_type": "recurring"},
    )

    async with mock_engine_room.build_async_client() as http:
        crm = CrmClient(http_client=http)
        first = await support_pipeline._handle_recurring_next_due(
            conversation, "I need help with an assignment",
            customer_config=product, crm_client=crm,
        )
        assert conversation.next_due_lookup_done is True
        second = await support_pipeline._handle_recurring_next_due(
            conversation, "anything else?", customer_config=product, crm_client=crm,
        )

    # The mock exposes no next-due route, so both miss -- the point is that
    # the flag is set on the first attempt and short-circuits the second.
    assert first is None and second is None


# ─── `C15`: portal credentials are encrypted, or not stored ───────────────


def test_portal_credentials_are_not_stored_without_an_encryption_key(monkeypatch):
    """Deny by default. `encrypt_value` silently returns plaintext when no key
    is configured, so storing unconditionally would write a password in clear
    -- failing closed costs one human round trip, failing open puts
    credentials in every database backup forever."""
    from app.services import field_encryption

    monkeypatch.setattr(field_encryption, "encryption_enabled", lambda: False)
    conversation = _conversation()

    support_pipeline._store_portal_credentials(conversation, "user: sara pass: hunter2")

    assert conversation.portal_credentials_encrypted is None


def test_portal_credentials_round_trip_through_encryption(monkeypatch):
    from app.services import field_encryption

    monkeypatch.setattr(field_encryption, "encryption_enabled", lambda: True)
    monkeypatch.setattr(field_encryption, "encrypt_value", lambda p: f"enc:v1:{p[::-1]}")
    monkeypatch.setattr(
        field_encryption, "decrypt_value", lambda s: s.removeprefix("enc:v1:")[::-1]
    )
    conversation = _conversation()
    secret = "user: sara pass: hunter2"

    support_pipeline._store_portal_credentials(conversation, secret)

    # Stored, but never in the clear.
    assert conversation.portal_credentials_encrypted is not None
    assert secret not in conversation.portal_credentials_encrypted
    # Readable only at the moment of use, through the one reader.
    assert support_pipeline.read_portal_credentials(conversation) == secret


def test_reading_portal_credentials_when_none_were_stored_is_empty_not_an_error():
    assert support_pipeline.read_portal_credentials(_conversation()) == ""
