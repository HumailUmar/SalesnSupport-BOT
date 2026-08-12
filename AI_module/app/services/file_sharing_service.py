"""File sharing — Support Bot Script §8, Phase 1.

*"In Phase 1, the bot cannot send files directly. File sending remains a
manual team task. The bot handles communication around file sharing."* So the
whole of this module is the communication half: tell the client their file is
coming, note it on the order, and notify whoever actually sends it.

Deliberately a sibling of ``priority_marking.py`` and built the same way, for
the same reason: the Question Bank's ``action_type`` bucket
(``crm_action_required``) is far too coarse to tell "send me my file" apart
from any other CRM action, and no subtype field exists anywhere in the schema.
An independent, testable detector is the honest way to spot it.

**§8's Phase-2 note is a design instruction, not a footnote:** *"Build the
file sharing notification system now so Phase 2 only adds the send mechanism.
Do not hardcode Phase 1 manual flow — keep it replaceable."* That is why
``request_file_sharing`` returns the client-facing text rather than sending
it, and why the notify/CRM-note half is separate from the reply half: Phase 2
replaces one call (the notification becomes an actual send) without touching
the detector, the CRM note, or the routing that gets here.
"""

from __future__ import annotations

import re

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.services.crm_client import CrmClient, CrmClientError
from app.services.escalation_service import (
    REASON_FILE_SHARING_REQUESTED,
    trigger_escalation,
)

# §8's verbatim client-facing line.
FILE_SHARING_MESSAGE = (
    "Your file will be shared with you via WhatsApp and the app shortly."
)

# §8's verbatim CRM note.
CRM_NOTE = "File sharing requested — pending manual send"

# A request for the FILE itself, not a question about the work.
#
# Two tiers on each side, because the same noun can mean the artifact or the
# job. "Send me the file" and "I need the softcopy" are both requests; "I need
# my assignment by Friday" is a deadline. So:
#
#   strong verb + any file word      -> request  ("send me my assignment")
#   weak verb   + STRONG file word   -> request  ("I need the softcopy")
#   weak verb   + weak file word     -> not a request  ("I need my assignment")
#
# `it` is deliberately weak-only: "can you send it?" right after a delivery
# notice is the commonest phrasing and needs a strong verb to qualify.
_STRONG_SEND_RE = re.compile(
    r"\b("
    r"send|sent|share|shared|forward|email|e-?mail|whats?app|deliver|upload|"
    r"attach|resend|re-?send"
    r")\b",
    re.IGNORECASE,
)
_WEAK_SEND_RE = re.compile(
    r"\b(give me|provide|need|want|get|receive|have)\b", re.IGNORECASE
)
# Unambiguously the artifact -- none of these is ever the job itself.
_STRONG_FILE_RE = re.compile(
    r"\b("
    r"file|files|document|documents|doc|docs|softcopy|soft copy|pdf|docx|"
    r"attachment|attachments|copy"
    r")\b",
    re.IGNORECASE,
)
# Also the name of the work, so these need a strong verb to count.
_WEAK_FILE_RE = re.compile(
    r"\b(assignment|report|dissertation|thesis|paper|draft|work|it)\b",
    re.IGNORECASE,
)

# Questions ABOUT a file that are not requests FOR it. "when will you send the
# file" is a status question the Question Bank answers with a deadline; the
# §8 flow would talk over that with "it'll be shared shortly", which is both
# less informative and a promise nobody made.
_STATUS_QUESTION_RE = re.compile(
    r"\b(when|what time|how long|why (?:has|have|hasn'?t|haven'?t)|is it (?:ready|done)|"
    r"has it been|have you (?:sent|shared)|did you send)\b",
    re.IGNORECASE,
)


def detect_file_sharing_request(text: str) -> bool:
    """True when the client is asking for their file to be sent to them.

    Status questions are rejected outright: "when will you send the file" is a
    deadline question the Question Bank answers with a real date, and talking
    over it with "it'll be shared shortly" is both less informative and a
    promise nobody made.

    Otherwise the tier rules above apply. The asymmetry in them is deliberate:
    a false positive sends one extra reassuring sentence and creates a team
    notification nobody needed, while a false negative leaves a client who
    asked for their work with a generic answer and no one told to send it.
    """
    message = text or ""
    if _STATUS_QUESTION_RE.search(message):
        return False
    strong_verb = bool(_STRONG_SEND_RE.search(message))
    weak_verb = bool(_WEAK_SEND_RE.search(message))
    strong_noun = bool(_STRONG_FILE_RE.search(message))
    weak_noun = bool(_WEAK_FILE_RE.search(message))
    if strong_verb and (strong_noun or weak_noun):
        return True
    return weak_verb and strong_noun


async def request_file_sharing(
    *,
    conversation: Conversation,
    customer_config: CustomerConfig | None,
    order_id: str | None,
    message_text: str,
    crm_client: CrmClient | None = None,
) -> str:
    """Run §8's Phase-1 flow and return the client-facing reply.

    Order of operations matters. The CRM note and the notification are both
    best-effort and neither is allowed to change what the client is told: the
    bot has committed to "your file will be shared shortly", and swallowing
    that promise because a CRM comment failed would be the worse outcome. The
    failures are logged loudly instead, because a dropped notification here
    means a client is waiting for a file nobody knows to send.

    ``order_id`` may be ``None`` (§3 could not identify one) -- the
    notification still fires, since a human can resolve which order it is and
    the alternative is silence.
    """
    client = crm_client or CrmClient()

    if order_id:
        try:
            await client.add_order_comment(str(order_id), text=CRM_NOTE)
        except CrmClientError as exc:
            logger.error(
                "file_sharing_note_failed conversation_id={} order_id={}: {}",
                conversation.id, order_id, exc,
            )

    # §8: "Bot triggers notification to team: file sharing required for
    # [Order ID] — [client name] — [channel]". Engine Room composes the team
    # notification from the conversation and order (§10.13), so the parts it
    # can look up itself are not duplicated into `trigger_text`; what it
    # cannot know is the channel the client expects it on.
    channel = getattr(conversation, "channel_type", None) or "chat"
    try:
        await trigger_escalation(
            conversation=conversation,
            product_id=getattr(customer_config, "id", None),
            reason=REASON_FILE_SHARING_REQUESTED,
            trigger_text=f"channel={channel} | {message_text[:200]}",
            crm_client=client,
            # §8 Phase 1: the team performs the send; the conversation stays
            # with the bot, which has just told the client the file is coming.
            notify_only=True,
        )
        logger.info(
            "file_sharing_requested conversation_id={} order_id={} channel={}",
            conversation.id, order_id, channel,
        )
    except CrmClientError as exc:
        logger.error(
            "file_sharing_notify_failed conversation_id={} order_id={}: {}",
            conversation.id, order_id, exc,
        )

    return FILE_SHARING_MESSAGE
