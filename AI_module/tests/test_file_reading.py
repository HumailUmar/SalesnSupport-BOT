"""TRD §4.5 File & Image Reading.

Two halves, both covered here:

* **Reading** — which uploads are supported, and the distinction between an
  unsupported type, an unreadable file and an empty one. The old
  ``extract_text`` collapsed all three into ``""``, which made §4.5's
  configurable unsupported-type message unreachable.
* **Merging** — the gate every extracted value passes before it can occupy a
  ``Conversation`` field. A brief is untrusted input that ends up in pricing
  keys, so these are the tests that matter: each one guards an invariant
  recorded in ``CLAUDE.md``, and a document must not be able to break a rule
  a typed message cannot break.
"""

from __future__ import annotations

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import document_intake_service as dis
from app.services import file_reading_service as frs


# ── Detect file uploads (§4.5 row 1) ────────────────────────────────────


@pytest.mark.parametrize(
    "filename,mime,expected",
    [
        ("brief.pdf", "application/pdf", frs.KIND_DOCUMENT),
        ("brief.docx", "", frs.KIND_DOCUMENT),
        ("notes.txt", "", frs.KIND_TEXT),
        ("notes.md", "", frs.KIND_TEXT),
        ("scan.jpg", "", frs.KIND_IMAGE),
        ("scan.jpeg", "", frs.KIND_IMAGE),
        ("scan.PNG", "", frs.KIND_IMAGE),
        ("archive.zip", "application/zip", frs.KIND_UNSUPPORTED),
        ("clip.mp4", "video/mp4", frs.KIND_UNSUPPORTED),
        ("legacy.doc", "", frs.KIND_UNSUPPORTED),
    ],
)
def test_classify_upload(filename, mime, expected):
    assert frs.classify_upload(filename, mime) == expected


def test_classify_upload_falls_back_to_mime_when_name_has_no_extension():
    # WhatsApp and some browsers send a name with no extension at all.
    assert frs.classify_upload("upload", "application/pdf") == frs.KIND_DOCUMENT
    assert frs.classify_upload("upload", "image/png") == frs.KIND_IMAGE


def test_supported_extensions_covers_every_type_the_client_named():
    supported = set(frs.supported_extensions())
    assert {"pdf", "docx", "txt", "jpg", "jpeg", "png"} <= supported


@pytest.mark.asyncio
async def test_unsupported_type_is_reported_as_such_not_as_empty():
    """The distinction §4.5's configurable message depends on."""
    result = await frs.read_upload(b"PK\x03\x04", filename="a.zip", mime_type="application/zip")
    assert result.unsupported
    assert result.reason == frs.REASON_UNSUPPORTED
    assert not result.ok


@pytest.mark.asyncio
async def test_image_without_a_vision_model_degrades_honestly():
    """No AI config -> no vision -> a reason, never a silent empty read."""
    result = await frs.read_upload(b"\x89PNG\r\n", filename="x.png", ai_config=None)
    assert not result.ok
    assert result.reason == frs.REASON_NO_VISION


@pytest.mark.asyncio
async def test_plain_text_is_read_through():
    body = b"Strategic Management\n\nDegree: MBA\n400 words"
    result = await frs.read_upload(body, filename="brief.txt", mime_type="text/plain")
    assert result.ok
    assert "Strategic Management" in result.text


@pytest.mark.asyncio
async def test_legacy_extract_text_still_returns_a_bare_string():
    """The WhatsApp attachment path predates ExtractionResult."""
    assert await frs.extract_text(b"hello", filename="a.txt") == "hello"
    assert await frs.extract_text(b"x", filename="a.zip") == ""


# ── Extraction parsing ──────────────────────────────────────────────────


def test_coerce_item_accepts_both_shapes_models_actually_return():
    assert dis._coerce_item("MBA").value == "MBA"
    assert dis._coerce_item({"value": "MBA", "source": "Degree: MBA"}).value == "MBA"
    assert dis._coerce_item({"value": "MBA"}).source == ""
    assert dis._coerce_item(400).value == "400"


@pytest.mark.parametrize("empty", [None, "", "  ", {"value": None}, {"value": "null"}, {"value": "N/A"}])
def test_coerce_item_treats_absent_values_as_absent(empty):
    assert dis._coerce_item(empty) is None


# ── Merging into the conversation ───────────────────────────────────────


def _extraction(**values: str) -> dis.DocumentExtraction:
    return dis.DocumentExtraction(
        values={k: dis.ExtractedValue(v) for k, v in values.items()},
        ok=True,
        reason="ok",
    )


def _conversation(**kwargs) -> Conversation:
    return Conversation(id="c1", product_id="p1", client_id="+971501234567", **kwargs)


def test_document_fields_fill_empty_conversation_fields():
    conv = _conversation()
    outcome = dis.apply_extracted_fields(
        conv,
        _extraction(
            university="University of Leicester",
            degree="MBA",
            task="Marketing assignment",
            length="2000 words",
        ),
    )
    assert conv.client_university == "University of Leicester"
    assert conv.client_degree == "MBA"
    assert conv.pending_order_task == "Marketing assignment"
    assert conv.order_length == "2000 words"
    assert set(outcome.accepted) == {"university", "degree", "task", "length"}


def test_document_never_overwrites_what_the_client_already_said():
    """The client's own words outrank a PDF."""
    conv = _conversation(
        client_university="Coventry University",
        client_degree="BSc",
        pending_order_task="Business Management Assignment",
    )
    outcome = dis.apply_extracted_fields(
        conv,
        _extraction(
            university="University of Leicester", degree="MBA", task="Marketing assignment"
        ),
    )
    assert conv.client_university == "Coventry University"
    assert conv.client_degree == "BSc"
    assert conv.pending_order_task == "Business Management Assignment"
    assert outcome.rejected["university"] == "already_known"
    assert outcome.rejected["degree"] == "already_known"
    assert outcome.rejected["task"] == "already_known"


def test_a_nationality_in_the_degree_slot_is_rejected():
    """The live bug that corrupted two fields at once, via a document."""
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, _extraction(degree="Emirati"))
    assert conv.client_degree is None
    assert outcome.rejected["degree"] == "implausible"


def test_a_topicless_task_is_not_stored():
    """A heading of pure filler is not something to put a price on."""
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, _extraction(task="the assignment"))
    assert conv.pending_order_task is None
    assert outcome.rejected["task"] == "no_topic"


def test_deadline_is_normalised_to_one_calendar_day():
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, _extraction(deadline="15 December 2026"))
    assert conv.confirmed_deadline == "15/12/2026"
    assert outcome.accepted["deadline"] == "15/12/2026"


def test_a_year_less_date_in_a_document_is_rejected_exactly_as_it_is_in_chat():
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, _extraction(deadline="24 July"))
    assert conv.confirmed_deadline is None
    assert outcome.rejected["deadline"] == "ambiguous"


def test_a_past_deadline_in_a_document_is_rejected():
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, _extraction(deadline="10 January 2020"))
    assert conv.confirmed_deadline is None
    assert outcome.rejected["deadline"] == "in_past"


def test_a_document_budget_is_never_stored_as_a_price():
    """A document is not a negotiating position: the number is reported for
    the ordinary stated-budget handler, and nothing about the price moves."""
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, _extraction(budget="AED 100"))
    assert outcome.budget == 100.0
    assert conv.negotiated_price is None
    assert conv.last_quoted_price is None


def test_nothing_is_applied_when_extraction_failed():
    conv = _conversation()
    outcome = dis.apply_extracted_fields(conv, dis.DocumentExtraction(ok=False, reason="unparsable"))
    assert not outcome.anything_accepted
    assert conv.pending_order_task is None


# ── Routing text (§4.5 "process extracted text") ────────────────────────


def test_routing_text_restates_the_request_so_the_funnel_reads_it_as_one():
    """Routing on the filename sent a client who had just uploaded their
    assignment into the support path ("I've made a note of that on your
    order") -- an order that did not exist."""
    text = dis.build_routing_text(
        _extraction(task="Marketing assignment", length="2000 words", deadline="15/12/2026"),
        "raw document text",
    )
    assert "Marketing assignment" in text
    assert "2000 words" in text
    assert "15/12/2026" in text


def test_routing_text_falls_back_to_the_document_when_nothing_was_extracted():
    text = dis.build_routing_text(dis.DocumentExtraction(ok=True), "Strategic Management brief body")
    assert "Strategic Management" in text


# ── Client-facing wording ───────────────────────────────────────────────


def test_summary_names_what_was_read():
    outcome = dis.MergeOutcome(accepted={"task": "Marketing assignment", "length": "2000 words"})
    summary = dis.summarize_for_client(outcome)
    assert "the assignment" in summary
    assert "the length" in summary


def test_summary_is_honest_when_nothing_usable_was_found():
    summary = dis.summarize_for_client(dis.MergeOutcome())
    assert "read your file" in summary
    assert "picked up" not in summary


def test_unsupported_message_is_configurable_and_defaults_to_the_trd_wording():
    class _Cfg:
        unsupported_file_message = "We only take PDFs here."

    assert dis._unsupported_message(_Cfg()) == "We only take PDFs here."
    assert "text, images, and document files" in dis._unsupported_message(None)
