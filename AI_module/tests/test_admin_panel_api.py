"""Admin Panel (Module 3) integration surface -- ARCHITECTURE.md §3.4.

Audit requested to confirm every TRD §7.2 "Integration with Freelancer 3
(Admin Panel)" call has a real, working endpoint, plus the CRUD Admin Panel
actually needs to be usable (create/edit/delete a product, manage Question
Bank scenarios) that §7.2's own read-only list didn't cover. Covers the two
genuinely new pieces this pass added: Question Bank CRUD (previously
missing entirely) and the `escalate_on_unpriceable_quote` field that had
been added to the ``CustomerConfig`` document but never exposed through the
Admin-facing schema/API (a real, previously-undocumented gap this file
also closes coverage for).
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app as fastapi_app
from tests.conftest import _auth_headers, engine_room_headers, other_admin_user  # noqa: F401


def _product_payload(**overrides) -> dict:
    payload = {
        "name": "Admin Panel Test Product",
        "agent_name": "Aisha",
    }
    payload.update(overrides)
    return payload


def _scenario_payload(**overrides) -> dict:
    payload = {
        "trigger_description": "Client asks about their order status",
        "bot_response": "Let me check that for you.",
        "action_type": "crm_read_respond",
        "order_id_required": True,
        "sort_order": 1,
        "active": True,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_create_customer_config_exposes_escalate_on_unpriceable_quote(client: AsyncClient):
    """Real, previously-undocumented gap: this field existed on the
    CustomerConfig document but was missing from both CustomerConfigCreate
    and CustomerConfigResponse -- Admin Panel had no way to read or set it."""
    resp = await client.post(
        "/api/agents/customer-configs",
        json=_product_payload(escalate_on_unpriceable_quote=False),
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["escalate_on_unpriceable_quote"] is False

    get_resp = await client.get(f"/api/agents/customer-configs/{body['id']}")
    assert get_resp.json()["escalate_on_unpriceable_quote"] is False

    # Default (omitted) is True, matching the document's own default.
    resp2 = await client.post("/api/agents/customer-configs", json=_product_payload(name="Default Product"))
    assert resp2.json()["escalate_on_unpriceable_quote"] is True


@pytest.mark.asyncio
async def test_question_bank_crud_round_trip(client: AsyncClient):
    product = (
        await client.post("/api/agents/customer-configs", json=_product_payload())
    ).json()
    product_id = product["id"]

    # Empty at first.
    list_resp = await client.get(f"/api/agents/customer-configs/{product_id}/question-bank")
    assert list_resp.status_code == 200
    assert list_resp.json() == []

    create_resp = await client.post(
        f"/api/agents/customer-configs/{product_id}/question-bank",
        json=_scenario_payload(),
    )
    assert create_resp.status_code == 201
    scenario = create_resp.json()
    assert scenario["product_id"] == product_id
    assert scenario["action_type"] == "crm_read_respond"
    scenario_id = scenario["id"]

    get_resp = await client.get(
        f"/api/agents/customer-configs/{product_id}/question-bank/{scenario_id}"
    )
    assert get_resp.status_code == 200
    assert get_resp.json()["trigger_description"] == "Client asks about their order status"

    patch_resp = await client.patch(
        f"/api/agents/customer-configs/{product_id}/question-bank/{scenario_id}",
        json={"bot_response": "Updated response text", "active": False},
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["bot_response"] == "Updated response text"
    assert updated["active"] is False
    # Untouched fields survive the partial update.
    assert updated["trigger_description"] == "Client asks about their order status"

    # Inactive scenario hidden from active_only=true, still visible by default.
    active_only_resp = await client.get(
        f"/api/agents/customer-configs/{product_id}/question-bank?active_only=true"
    )
    assert active_only_resp.json() == []
    all_resp = await client.get(f"/api/agents/customer-configs/{product_id}/question-bank")
    assert len(all_resp.json()) == 1

    delete_resp = await client.delete(
        f"/api/agents/customer-configs/{product_id}/question-bank/{scenario_id}"
    )
    assert delete_resp.status_code == 204
    missing_resp = await client.get(
        f"/api/agents/customer-configs/{product_id}/question-bank/{scenario_id}"
    )
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_question_bank_rejects_invalid_action_type(client: AsyncClient):
    product = (
        await client.post("/api/agents/customer-configs", json=_product_payload())
    ).json()
    resp = await client.post(
        f"/api/agents/customer-configs/{product['id']}/question-bank",
        json=_scenario_payload(action_type="not_a_real_action"),
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_question_bank_reseed_defaults(client: AsyncClient):
    product = (
        await client.post("/api/agents/customer-configs", json=_product_payload())
    ).json()
    product_id = product["id"]

    reseed_resp = await client.post(
        f"/api/agents/customer-configs/{product_id}/question-bank/reseed-defaults"
    )
    assert reseed_resp.status_code == 200
    assert reseed_resp.json()["scenario_count"] == 40

    list_resp = await client.get(f"/api/agents/customer-configs/{product_id}/question-bank")
    assert len(list_resp.json()) == 40

    # Idempotent -- re-running doesn't duplicate.
    reseed_again = await client.post(
        f"/api/agents/customer-configs/{product_id}/question-bank/reseed-defaults"
    )
    assert reseed_again.json()["scenario_count"] == 40
    list_resp2 = await client.get(f"/api/agents/customer-configs/{product_id}/question-bank")
    assert len(list_resp2.json()) == 40


@pytest.mark.asyncio
async def test_question_bank_isolated_between_admins(client: AsyncClient, other_admin_user):
    """A product's Question Bank is a sub-resource of its CustomerConfig --
    same ownership scoping (admin user_id), so a second admin can't read,
    edit, or delete another admin's scenarios, matching the isolation rule
    ARCHITECTURE.md §5 already requires for product config itself."""
    product = (
        await client.post("/api/agents/customer-configs", json=_product_payload())
    ).json()
    product_id = product["id"]
    scenario = (
        await client.post(
            f"/api/agents/customer-configs/{product_id}/question-bank",
            json=_scenario_payload(),
        )
    ).json()

    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as other_client:
        other_client.headers.update(_auth_headers(other_admin_user))

        list_resp = await other_client.get(f"/api/agents/customer-configs/{product_id}/question-bank")
        assert list_resp.status_code == 404

        get_resp = await other_client.get(
            f"/api/agents/customer-configs/{product_id}/question-bank/{scenario['id']}"
        )
        assert get_resp.status_code == 404

        create_resp = await other_client.post(
            f"/api/agents/customer-configs/{product_id}/question-bank", json=_scenario_payload()
        )
        assert create_resp.status_code == 404


@pytest.mark.asyncio
async def test_hand_over_to_bot_endpoint_exists_and_releases(client: AsyncClient):
    """ARCHITECTURE.md §3.4's mapping of TRD's `POST /api/v1/conversation/
    reactivate` -> the existing `POST /api/bot/mode/force-support` -- smoke
    test that it's reachable and returns the documented shape (full
    escalation-lifecycle coverage already exists in
    tests/test_phase7_escalation_voice_file.py; this just confirms the
    route Admin Panel would actually call)."""
    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as unauth_client:
        resp = await unauth_client.post(
            "/api/bot/mode/force-support", json={"conversation_id": "does-not-exist"},
            headers=engine_room_headers(),
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"ok": True, "released": 0}
