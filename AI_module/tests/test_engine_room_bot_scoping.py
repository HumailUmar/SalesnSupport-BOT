"""Engine Room multi-bot scoping: ``?bot_id=`` attachment and link durability.

Engine Room hosts several independent Bots per tenant and shows a record with
no ``bot_id`` from *every* bot's workspace (deliberately, so conversations
from a product that was never linked don't vanish). So an untagged record is
silent: the call succeeds, the record exists, and the only symptom is two
bots' data being indistinguishable days later.

Two halves are tested here, both from a live report where a new bot's
conversations showed under every bot:

1. The transport attaches the id for exactly the bot-scoped paths, from
   exactly one source (``CustomerConfig.engine_room_bot_id``), and no call
   site handles it -- ``services/crm_client.py``.
2. An update payload can never silently *lose* that link --
   ``services/agent_service.py::_resolve_engine_room_bot_link``.

Pure unit tests -- no Mongo and no HTTP; ``CustomerConfig`` is instantiated as
a plain pydantic model and ``_with_bot_id`` is a pure function of its inputs.
"""

from __future__ import annotations

import pytest

from app.mongo.documents.customer import CustomerConfig
from app.services.agent_service import _resolve_engine_room_bot_link
from app.services.crm_client import _BOT_SCOPED_PATHS, CrmClient


BOT_ID = "022ab2f9-36a1-4621-96fb-1e6dbf49ff75"
OTHER_BOT_ID = "9f1e7d34-0000-4000-8000-abcdefabcdef"

# One representative record-CREATING path per Engine Room resource. These are
# the calls whose rows land in a bot's workspace.
CREATING_PATHS = [
    "/api/v1/engine-room/crm/client",
    "/api/v1/engine-room/crm/order",
    "/api/v1/engine-room/negotiation/start",
    "/api/v1/engine-room/payments/create-link",
    "/api/v1/engine-room/instalments/create",
    "/api/v1/engine-room/pricing/rules",
]


def _config(**kwargs) -> CustomerConfig:
    kwargs.setdefault("name", "Sales Bot")
    kwargs.setdefault("user_id", "user-1")
    return CustomerConfig(**kwargs)


# ─── Attachment ────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", CREATING_PATHS)
def test_bot_scoped_paths_carry_the_id(path: str) -> None:
    client = CrmClient(bot_id=BOT_ID)
    assert client._with_bot_id(path, None) == {"bot_id": BOT_ID}


@pytest.mark.parametrize("path", CREATING_PATHS)
def test_existing_params_are_preserved(path: str) -> None:
    client = CrmClient(bot_id=BOT_ID)
    assert client._with_bot_id(path, {"tenant_id": "t1"}) == {
        "tenant_id": "t1",
        "bot_id": BOT_ID,
    }


@pytest.mark.parametrize(
    "path",
    [
        # Located by conversation/plan/payment/client id, which already
        # identifies the row uniquely -- deliberately NOT scoped.
        "/api/v1/engine-room/negotiation/advance",
        "/api/v1/engine-room/payments/status/abc",
        "/api/v1/engine-room/escalation/handover-to-bot",
    ],
)
def test_unscoped_paths_are_untouched(path: str) -> None:
    client = CrmClient(bot_id=BOT_ID)
    assert client._with_bot_id(path, None) is None
    assert client._with_bot_id(path, {"a": 1}) == {"a": 1}


def test_no_bot_id_omits_the_parameter_entirely() -> None:
    """An unlinked product must behave exactly as it did before scoping
    existed: the parameter is optional and Engine Room falls back to
    tenant-wide behaviour without it. Sending ``bot_id=None`` or ``""``
    instead would be a different, wrong request."""
    client = CrmClient()
    for path in CREATING_PATHS:
        assert client._with_bot_id(path, None) is None
        assert client._with_bot_id(path, {"a": 1}) == {"a": 1}


def test_blank_bot_id_is_treated_as_unlinked() -> None:
    for blank in ("", "   ", None):
        assert CrmClient(bot_id=blank)._bot_id is None


def test_explicit_bot_id_in_params_wins() -> None:
    client = CrmClient(bot_id=BOT_ID)
    assert client._with_bot_id(CREATING_PATHS[0], {"bot_id": OTHER_BOT_ID}) == {
        "bot_id": OTHER_BOT_ID
    }


def test_for_config_reads_the_link_off_the_product() -> None:
    client = CrmClient.for_config(_config(id="p1", engine_room_bot_id=BOT_ID))
    assert client._bot_id == BOT_ID
    # Carried for diagnostics only -- never sent on the wire.
    assert client._product_id == "p1"
    assert "product_id" not in (client._with_bot_id(CREATING_PATHS[0], None) or {})


def test_for_config_on_an_unlinked_or_missing_product_is_unscoped() -> None:
    assert CrmClient.for_config(_config(id="p1"))._bot_id is None
    assert CrmClient.for_config(None)._bot_id is None


def test_explicit_none_opts_out_of_scoping() -> None:
    """``find_client``'s untagged-client fallback (SUPPORT_BOT_IMPLEMENTATION.md
    §12.2/§12.8): Engine Room's ``GET /crm/client`` 404s for a client whose row
    has a null ``bot_id``, so the retry must go out with NO parameter at all.
    An empty ``?bot_id=`` is a different request from an absent one."""
    client = CrmClient(bot_id=BOT_ID)
    path = "/api/v1/engine-room/crm/client"

    assert client._with_bot_id(path, {"phone_number": "+971501234567", "bot_id": None}) == {
        "phone_number": "+971501234567"
    }
    # Nothing but the opt-out key -> no params at all, not an empty dict.
    assert client._with_bot_id(path, {"bot_id": None}) is None
    # The ordinary call is unaffected.
    assert client._with_bot_id(path, {"phone_number": "+971501234567"}) == {
        "phone_number": "+971501234567",
        "bot_id": BOT_ID,
    }


def test_every_scoped_path_is_a_full_engine_room_path() -> None:
    """Guards a typo in the table: ``_with_bot_id`` matches the path string
    exactly, so a missing prefix silently un-scopes an endpoint."""
    for path in _BOT_SCOPED_PATHS:
        assert path.startswith("/api/v1/engine-room/"), path


# ─── Link durability across updates ────────────────────────────────────


def test_omitted_key_leaves_the_link_alone() -> None:
    config = _config(id="p1", engine_room_bot_id=BOT_ID)
    update: dict = {"name": "Renamed"}
    _resolve_engine_room_bot_link(config, update)
    assert update == {"name": "Renamed"}
    assert config.engine_room_bot_id == BOT_ID


def test_explicit_null_never_clears_the_link() -> None:
    """Engine Room's Persona tab round-trips the whole config it last read; a
    payload assembled before the link existed would otherwise un-tag every
    future record on an unrelated save."""
    config = _config(id="p1", engine_room_bot_id=BOT_ID)
    update: dict = {"name": "Renamed", "engine_room_bot_id": None}
    _resolve_engine_room_bot_link(config, update)
    assert "engine_room_bot_id" not in update
    assert config.engine_room_bot_id == BOT_ID


def test_empty_string_is_the_deliberate_unlink() -> None:
    config = _config(id="p1", engine_room_bot_id=BOT_ID)
    update: dict = {"engine_room_bot_id": ""}
    _resolve_engine_room_bot_link(config, update)
    assert update["engine_room_bot_id"] is None


def test_a_new_id_replaces_the_old_one() -> None:
    config = _config(id="p1", engine_room_bot_id=BOT_ID)
    update: dict = {"engine_room_bot_id": OTHER_BOT_ID}
    _resolve_engine_room_bot_link(config, update)
    assert update["engine_room_bot_id"] == OTHER_BOT_ID


def test_whitespace_is_stripped_before_storage() -> None:
    config = _config(id="p1")
    update: dict = {"engine_room_bot_id": f"  {BOT_ID}  "}
    _resolve_engine_room_bot_link(config, update)
    assert update["engine_room_bot_id"] == BOT_ID


def test_setting_a_link_on_a_previously_unlinked_product() -> None:
    config = _config(id="p1")
    update: dict = {"engine_room_bot_id": BOT_ID}
    _resolve_engine_room_bot_link(config, update)
    assert update["engine_room_bot_id"] == BOT_ID
