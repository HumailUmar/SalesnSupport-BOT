"""Phase 1 — Product Config Extension + Multi-Product Isolation.

Covers PROMPTS.md's Phase 1 Test Prompt:
1. Two products with different persona settings never leak into each other's
   config response.
2. Querying conversations for product A using product B's product_id
   (customer_id) filter returns zero results.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient


def _product_payload(**overrides) -> dict:
    payload = {
        "name": "Test Product",
        "agent_name": "Aisha",
        "business_name": "Acme Study Abroad",
        "tone": "friendly",
        "response_style": "concise",
        "ai_identity_script": "I'm Aisha, your Acme assistant.",
        "out_of_context_message": "Let me connect you with a human agent.",
        "emoji_enabled": True,
        "language_default": "en",
        "language_auto_detect": True,
        "session_timeout_hours": 24,
        "debounce_window_seconds": 10,
        "memory_window_n": 20,
        "price_validity_hours": 24,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_product_config_crud_round_trip(client: AsyncClient):
    create_resp = await client.post(
        "/api/agents/customer-configs", json=_product_payload(name="CRUD Product")
    )
    assert create_resp.status_code == 201
    product = create_resp.json()
    product_id = product["id"]
    assert product["agent_name"] == "Aisha"

    get_resp = await client.get(f"/api/agents/customer-configs/{product_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["business_name"] == "Acme Study Abroad"

    update_resp = await client.put(
        f"/api/agents/customer-configs/{product_id}",
        json=_product_payload(name="CRUD Product", tone="formal"),
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["tone"] == "formal"

    delete_resp = await client.delete(f"/api/agents/customer-configs/{product_id}")
    assert delete_resp.status_code == 204

    missing_resp = await client.get(f"/api/agents/customer-configs/{product_id}")
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_persona_settings_never_leak_between_products(client: AsyncClient):
    product_a = (
        await client.post(
            "/api/agents/customer-configs",
            json=_product_payload(
                name="Product A",
                agent_name="Aisha",
                business_name="Acme Study Abroad",
                tone="friendly",
                language_default="en",
                out_of_context_message="A: let me get a human.",
            ),
        )
    ).json()
    product_b = (
        await client.post(
            "/api/agents/customer-configs",
            json=_product_payload(
                name="Product B",
                agent_name="Yusuf",
                business_name="Zenith Visas",
                tone="formal",
                language_default="ar",
                out_of_context_message="B: escalating to support.",
            ),
        )
    ).json()

    fetched_a = (
        await client.get(f"/api/agents/customer-configs/{product_a['id']}")
    ).json()
    fetched_b = (
        await client.get(f"/api/agents/customer-configs/{product_b['id']}")
    ).json()

    assert fetched_a["agent_name"] == "Aisha"
    assert fetched_a["business_name"] == "Acme Study Abroad"
    assert fetched_a["tone"] == "friendly"
    assert fetched_a["language_default"] == "en"
    assert fetched_a["out_of_context_message"] == "A: let me get a human."

    assert fetched_b["agent_name"] == "Yusuf"
    assert fetched_b["business_name"] == "Zenith Visas"
    assert fetched_b["tone"] == "formal"
    assert fetched_b["language_default"] == "ar"
    assert fetched_b["out_of_context_message"] == "B: escalating to support."

    # No cross-contamination in either direction.
    assert fetched_a["agent_name"] != fetched_b["agent_name"]
    assert fetched_a["id"] != fetched_b["id"]
    for key in ("agent_name", "business_name", "tone", "language_default", "out_of_context_message"):
        assert fetched_a[key] != fetched_b[key]


@pytest.mark.asyncio
async def test_conversations_isolated_by_product_id(client: AsyncClient):
    product_a = (
        await client.post(
            "/api/agents/customer-configs", json=_product_payload(name="Product A")
        )
    ).json()
    product_b = (
        await client.post(
            "/api/agents/customer-configs", json=_product_payload(name="Product B")
        )
    ).json()

    create_conv_resp = await client.post(
        "/api/chat/conversations",
        json={"title": "Product A conversation", "customer_id": product_a["id"]},
    )
    assert create_conv_resp.status_code == 201
    conversation = create_conv_resp.json()
    assert conversation["customer_id"] == product_a["id"]

    # Querying with product A's own id finds it.
    own_list = await client.get(
        "/api/chat/conversations", params={"customer_id": product_a["id"]}
    )
    assert own_list.status_code == 200
    own_body = own_list.json()
    assert own_body["total"] == 1
    assert [c["id"] for c in own_body["items"]] == [conversation["id"]]

    # Querying product A's conversation using product B's product_id filter
    # must return zero results.
    cross_list = await client.get(
        "/api/chat/conversations", params={"customer_id": product_b["id"]}
    )
    assert cross_list.status_code == 200
    cross_body = cross_list.json()
    assert cross_body["total"] == 0
    assert cross_body["items"] == []
