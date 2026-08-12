"""Support Bot Script §8 File Sharing — Phase 1.

*"In Phase 1, the bot cannot send files directly. File sending remains a manual
team task. The bot handles communication around file sharing."* So the whole of
this is the communication half: tell the client, note it on the order, notify
whoever sends it.

Pure unit tests — the detector is a pure function, and `request_file_sharing`
takes its CRM client by injection.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.services import file_sharing_service
from app.services.crm_client import CrmClientError


# ─── Detection ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "message",
    [
        # strong verb + any file word
        "please send me my file",
        "can you share the document?",
        "share it on whatsapp",
        "email me the pdf",
        "resend the attachment please",
        "can you send it?",
        "forward my assignment please",
        # weak verb + unambiguous artifact
        "I need the softcopy",
        "I want a copy",
        "can I get the docx",
    ],
)
def test_file_requests_are_detected(message):
    assert file_sharing_service.detect_file_sharing_request(message) is True


@pytest.mark.parametrize(
    "message",
    [
        # Status questions -- the Question Bank answers these with a real date,
        # and "it'll be shared shortly" is both vaguer and a promise nobody made.
        "when will you send the file?",
        "has it been sent yet?",
        "why hasn't the file been shared?",
        "how long until you send the document?",
        # Weak verb + a noun that is also the JOB, not the artifact.
        "I need my assignment by friday",
        "i need a new marketing assignment",
        "I want a dissertation done",
        # Nothing to do with files at all.
        "what is the status of my order",
        "thanks a lot",
    ],
)
def test_non_requests_are_rejected(message):
    assert file_sharing_service.detect_file_sharing_request(message) is False


def test_empty_input_is_safe():
    assert file_sharing_service.detect_file_sharing_request("") is False
    assert file_sharing_service.detect_file_sharing_request(None) is False


# ─── The Phase-1 flow ──────────────────────────────────────────────────


class _StubCrm:
    def __init__(self, *, comment_raises: bool = False, escalate_raises: bool = False):
        self.comments: list[tuple[str, str]] = []
        self.escalations: list[dict] = []
        self._comment_raises = comment_raises
        self._escalate_raises = escalate_raises

    async def add_order_comment(self, order_id: str, *, text: str):
        if self._comment_raises:
            raise CrmClientError("crm down")
        self.comments.append((order_id, text))
        return {}

    async def trigger_escalation(self, **kwargs):
        if self._escalate_raises:
            raise CrmClientError("crm down")
        self.escalations.append(kwargs)
        return {"escalation_id": "esc-1"}


def _conversation(**kwargs) -> Conversation:
    kwargs.setdefault("id", str(uuid.uuid4()))
    kwargs.setdefault("status", "ACTIVE")
    return Conversation(**kwargs)


def _product() -> CustomerConfig:
    return CustomerConfig(id="prod-1", name="DSS", user_id="user-1")


@pytest.mark.asyncio
async def test_the_client_gets_the_scripts_exact_sentence(monkeypatch):
    calls: list[dict] = []

    async def _fake_trigger(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(file_sharing_service, "trigger_escalation", _fake_trigger)
    crm = _StubCrm()

    reply = await file_sharing_service.request_file_sharing(
        conversation=_conversation(),
        customer_config=_product(),
        order_id="ORD-1",
        message_text="please send me my file",
        crm_client=crm,
    )

    assert reply == file_sharing_service.FILE_SHARING_MESSAGE
    assert reply == (
        "Your file will be shared with you via WhatsApp and the app shortly."
    )


@pytest.mark.asyncio
async def test_the_crm_note_is_the_scripts_exact_text(monkeypatch):
    async def _fake_trigger(**kwargs):
        return None

    monkeypatch.setattr(file_sharing_service, "trigger_escalation", _fake_trigger)
    crm = _StubCrm()

    await file_sharing_service.request_file_sharing(
        conversation=_conversation(),
        customer_config=_product(),
        order_id="ORD-1",
        message_text="send me the file",
        crm_client=crm,
    )

    assert crm.comments == [("ORD-1", "File sharing requested — pending manual send")]


@pytest.mark.asyncio
async def test_the_team_notification_carries_the_channel(monkeypatch):
    """§8: "notification to team: file sharing required for [Order ID] —
    [client name] — [channel]". Client and order are composed Engine Room's
    side (§10.13); the channel is the part only this module knows."""
    calls: list[dict] = []

    async def _fake_trigger(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(file_sharing_service, "trigger_escalation", _fake_trigger)

    await file_sharing_service.request_file_sharing(
        conversation=_conversation(channel_type="whatsapp"),
        customer_config=_product(),
        order_id="ORD-1",
        message_text="send me the file",
        crm_client=_StubCrm(),
    )

    assert len(calls) == 1
    assert calls[0]["reason"] == file_sharing_service.REASON_FILE_SHARING_REQUESTED
    assert "channel=whatsapp" in calls[0]["trigger_text"]


@pytest.mark.asyncio
async def test_no_order_still_notifies(monkeypatch):
    """§3 could not identify one, but a human can — silence is the worse
    outcome, and the client has already been promised their file."""
    calls: list[dict] = []

    async def _fake_trigger(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(file_sharing_service, "trigger_escalation", _fake_trigger)
    crm = _StubCrm()

    reply = await file_sharing_service.request_file_sharing(
        conversation=_conversation(),
        customer_config=_product(),
        order_id=None,
        message_text="send me the file",
        crm_client=crm,
    )

    assert reply == file_sharing_service.FILE_SHARING_MESSAGE
    assert crm.comments == []          # nothing to comment on
    assert len(calls) == 1             # but the team is still told


@pytest.mark.asyncio
async def test_crm_failures_never_change_what_the_client_is_told(monkeypatch):
    """The bot has committed to "your file will be shared shortly"; swallowing
    that promise because a CRM comment failed would be the worse outcome."""
    async def _raising_trigger(**kwargs):
        raise CrmClientError("crm down")

    monkeypatch.setattr(file_sharing_service, "trigger_escalation", _raising_trigger)

    reply = await file_sharing_service.request_file_sharing(
        conversation=_conversation(),
        customer_config=_product(),
        order_id="ORD-1",
        message_text="send me the file",
        crm_client=_StubCrm(comment_raises=True),
    )

    assert reply == file_sharing_service.FILE_SHARING_MESSAGE


@pytest.mark.asyncio
async def test_phase_2_replaceability(monkeypatch):
    """§8's Phase-2 note is a design instruction: "Build the file sharing
    notification system now so Phase 2 only adds the send mechanism." This is
    the property that makes that true — the function RETURNS the client text
    rather than sending it, so Phase 2 swaps the notification for an actual
    send and touches nothing else."""
    async def _fake_trigger(**kwargs):
        return None

    monkeypatch.setattr(file_sharing_service, "trigger_escalation", _fake_trigger)

    result = await file_sharing_service.request_file_sharing(
        conversation=_conversation(),
        customer_config=_product(),
        order_id="ORD-1",
        message_text="send me the file",
        crm_client=_StubCrm(),
    )

    assert isinstance(result, str) and result
