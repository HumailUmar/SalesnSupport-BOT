"""Per-conversation debounce/batching for rapid-fire messages (Phase 2).

A user who sends several WhatsApp messages in quick succession ("wait",
"actually", "how much is it") should get one reply that accounts for all of
them, not one reply per message. This is a classic reset-on-activity
debounce keyed by conversation id: every call registers a new "generation"
for that conversation and waits out `window_seconds`; if a newer generation
was registered before the wait elapsed, this call was superseded and does
nothing. Only the call backing the *last* message in a burst ever proceeds,
after a full quiet window with no further messages.

State is process-local (in-memory), matching the existing precedent for
ephemeral per-process coordination in this codebase (`app/customer/manager.py`
for live-chat agent presence — see CLAUDE.md). It does not coordinate across
multiple app replicas; this module only runs against a single app container
per docker-compose.yml.
"""

from __future__ import annotations

import asyncio
import re
from typing import Awaitable, Callable

_generations: dict[str, int] = {}
_lock = asyncio.Lock()

# ── Incomplete-fragment detection ───────────────────────────────────────
# A real person often sends the *start* of a thought ("I want", "I need
# help") as its own message, then keeps typing the rest well after a normal
# debounce window would have already elapsed -- unlike a burst of already-
# separate messages (the 2s-default case above), an unfinished sentence
# needs real time for someone to actually finish typing it, not just a
# couple of seconds. This isn't only "I want"/"I have"-style openers --
# a fragment can trail off mid-sentence too ("is about", "the topic"), so
# three complementary signals are checked below rather than one fixed
# phrase list; a small allowlist of genuinely complete short replies keeps
# this from delaying a real one-word answer ("yes", "stripe", an order id).
INCOMPLETE_FRAGMENT_WAIT_SECONDS = 90.0

# 1. Ends on an unfinished intent phrase ("I want", "can you", "I need")
#    with NOTHING after it -- checked anywhere in the message, not just at
#    position 0, so a greeting-prefixed message ("hi i want") is still
#    caught, not just a bare "i want" on its own. Verb-based phrases only
#    here -- safe to search anywhere since a complete sentence essentially
#    never ends on a dangling "i want"/"can you" with nothing following it
#    unless it truly means that.
#
#    Strictly nothing after (`\s*$`), NOT "up to one word after": the old
#    `\S{0,30}$` tail also flagged "intent verb + one complete object word"
#    -- "no i need discount" (a live mid-negotiation objection) was held 90s
#    as an unfinished thought, the client sent "?", and the superseded turn
#    produced a generic LLM reply instead of the next ladder stage. One
#    trailing word is routinely a complete statement ("i need discount",
#    "i need help", "i want refund"); when the trailing word really is
#    dangling it is a function word ("i need a", "i want to"), which check
#    #2 below already catches on its own.
_INCOMPLETE_FRAGMENT_RE = re.compile(
    r"\b(i\s*(?:want|need|have|would\s*like|wanna|gotta|got)|"
    r"i'?m\s*(?:looking|trying|hoping)|i'?d\s*like|"
    r"we\s*(?:want|need|have)|"
    r"can\s*you|could\s*you|would\s*you|"
    r"can\s*i|could\s*i)\b\s*$",
    re.IGNORECASE,
)

# 1b. Same idea, but these two noun-phrase triggers ("my order", "it's
#     about") are common tail ends of an otherwise complete, longer
#     question ("what is my order status", "let me know what it's about")
#     -- only counted as an incomplete fragment when they're essentially
#     the whole message (leading, not buried after other content). Same
#     `\s*$` tail as #1 above: one trailing word after the trigger is
#     routinely the complete answer itself ("my order ABC-123", "it's about
#     marketing"), while a genuinely dangling function word after it ("my
#     order is") is #2's job.
_INCOMPLETE_FRAGMENT_LEADING_RE = re.compile(
    r"^\s*(my\s*(?:name|order|assignment)|"
    r"it'?s\s*(?:about|regarding|for))\b\s*$",
    re.IGNORECASE,
)

# 2. Trails off *ending* on a dangling closed-class word ("is about",
#    "and", "regarding", "can you help me with a") -- the back half of a
#    thought instead of the front half. Deliberately checks *grammatical
#    category*, not a curated phrase list: English articles, prepositions,
#    conjunctions, and auxiliary/modal verbs are closed word classes (a
#    fixed, exhaustive set a language doesn't add new members to, unlike
#    open classes like nouns/verbs) -- no grammatical English sentence
#    legitimately ends on a bare, unattached one of these (an article/
#    preposition/conjunction always grammatically requires something after
#    it; an auxiliary/modal always requires a following verb). Listing the
#    closed class itself is what makes this general-purpose across *any*
#    wording, the same way a part-of-speech tagger's lexicon for these
#    categories would look -- it's categorically different from hardcoding
#    specific expected phrases ("I want", "about us"), which is what #1
#    above deliberately avoids doing for content words.
#
#    No length cap (unlike #3/#4 below) -- ending on one of these words is
#    close to unambiguous regardless of how many words came before it
#    ("Can you help me with a" is exactly as incomplete as "with a" alone).
#    The one real false-positive class this accepts is a handful of
#    phrasal verbs where the closed-class word is actually the verb's own
#    particle, not a dangling function word ("send it in", "count me in",
#    "what's going on") -- rare enough, and low-cost enough (an up-to-90s
#    reply delay, not a functional error) given the debounce mechanism
#    already recovers gracefully if no follow-up ever arrives, that this is
#    an accepted, documented trade-off rather than something to special-case.
_DANGLING_TRAILING_WORD_RE = re.compile(
    r"\b("
    # Articles -- always require a following noun, no ambiguity at all.
    r"a|an|the|"
    # Other determiners -- same "always needs a noun after" property,
    # except this|that|these|those, which are demonstratives that can also
    # stand alone as a complete pronoun ("I already have this") -- keeping
    # only the ones with no legitimate standalone reading avoids that risk.
    r"my|your|his|her|our|their|its|it's|"
    # Prepositions (Backend/Sales-Script-independent -- this is just the
    # standard closed set of English prepositions).
    r"about|above|across|after|against|along|among|around|as|at|before|"
    r"behind|below|beneath|beside|between|beyond|by|despite|down|during|"
    r"except|for|from|in|inside|into|near|of|off|on|onto|out|outside|"
    r"over|past|regarding|since|through|throughout|to|toward|towards|"
    r"under|underneath|until|unto|up|upon|with|within|without|"
    # Coordinating/subordinating conjunctions.
    r"and|or|but|nor|yet|so|because|if|unless|while|although|though|"
    r"whether|whereas|which|"
    # Auxiliary/modal verbs -- always require a following main verb.
    r"is|are|was|were|am|be|been|being|"
    r"have|has|had|do|does|did|"
    r"can|could|shall|should|will|would|may|might|must"
    r")\s*$",
    re.IGNORECASE,
)

# 3. A bare "[article/possessive] + [single noun]" with no verb at all
#    ("the topic", "my order") -- reads like "the topic [is ...]" cut short
#    before the actual content. Exactly two tokens on purpose -- three
#    ("an another assignment", "my new assignment") reads as a complete,
#    if slightly informal, noun phrase rather than an obvious cutoff.
_BARE_DETERMINER_PHRASE_RE = re.compile(
    r"^(?:the|a|an|my|your|this|these|those)\s+\S+$",
    re.IGNORECASE,
)

# 4. *Starts* with a continuation/connective word ("to do X", "and Y",
#    "because Z") -- reads like the back half of a sentence begun in a
#    previous message, the mirror image of #1 above. Also gated to short
#    messages (<=4 words) below. The "to much/expensive/high/..." exclusion
#    stops this from colliding with a typo'd price objection ("to much" for
#    "too much") -- that's a complete (if misspelled) statement on its own,
#    not a continuation fragment (see negotiation_service.py's own "to/too"
#    typo handling).
_LEADING_CONTINUATION_RE = re.compile(
    r"^(?:to(?!\s+(?:much|expensive|high|costly|pricey|steep)\b)|"
    r"and|or|because|so|which|that|regarding|about|for|with|of|from|on|in)\b",
    re.IGNORECASE,
)

# 5. Ends on a relative/subordinating conjunction immediately followed by a
#    personal pronoun with nothing after it ("an assignment that I", "the
#    report which we", "wondering if you", "let me know when we") --
#    always incomplete regardless of message length, unlike checks
#    #2/#3/#4 above (no real sentence legitimately ends on a bare "that
#    I"/"if you" with nothing following -- the pronoun is always the
#    subject of a clause whose verb was about to come next). #2's plain
#    "ends on a bare closed-class word" check above deliberately doesn't
#    cover this shape: "you"/"we"/"I" etc. are personal pronouns that
#    legitimately end plenty of complete sentences on their own ("I trust
#    you"), so only the *combination* of conjunction-then-pronoun (never
#    grammatical as a sentence ending on its own) is a safe signal here.
_DANGLING_RELATIVE_CLAUSE_RE = re.compile(
    r"\b(?:that|which|who|whom|if|when|while|because|unless|although|"
    r"though|whether|since|as|until|before|after)\s+"
    r"(?:i|you|we|they|he|she|it)\s*$",
    re.IGNORECASE,
)

# Short replies that are genuinely complete on their own -- excluded from
# checks #2/#3/#4 above so a real one-word answer never gets stuck waiting.
_KNOWN_COMPLETE_SHORT_REPLIES = {
    "hi", "hello", "hey", "hiya", "yo",
    "yes", "no", "ok", "okay", "sure", "nope", "yep", "yeah", "nah",
    "stripe", "meezan", "full", "instalment", "installment",
    "cancel", "continue", "thanks", "thank you",
    # DSS Script S2 intake answers. Same case as the gateway/plan replies
    # above: these are complete answers to a specific question the bot just
    # asked ("who referred you to us?", "Bachelors or Masters?"), but they
    # are shaped like bare determiner phrases, so the generic fragment
    # detector holds them as unfinished thoughts and the answer arrives
    # ~90s late (or folded into the client's next, unrelated message).
    "my friend", "a friend", "friend", "my classmate", "a classmate",
    "my colleague", "a colleague", "my senior", "a senior", "my brother",
    "my sister", "my cousin", "google", "instagram", "facebook", "tiktok",
    "bachelors", "masters", "bachelor", "master", "no one", "nobody",
}
_ID_LIKE_RE = re.compile(r"^[A-Za-z]{0,4}-?\d{3,}[A-Za-z0-9\-]*$")


def looks_like_incomplete_fragment(text: str) -> bool:
    """True for a message that reads like an unfinished thought -- the
    start of one ("I want", "hi I want"), the tail end of one trailing off
    ("is about", "the topic"), or the back half of one picking up where a
    previous message left off ("to do an assignment") -- the "give them a
    few more seconds" signal. A message ending in `.`/`?`/`!` is treated as
    intentionally complete even if it matches one of these shapes (e.g. "I
    want a refund." is a finished sentence, not a fragment), and a short
    reply known to stand on its own (see `_KNOWN_COMPLETE_SHORT_REPLIES`) or
    an order-id-like token is never flagged regardless of shape.

    Deliberately checks message *shape* (dangling/trailing function words,
    an intent verb with nothing after it) rather than one fixed phrase
    list -- new scenarios shouldn't need their own keyword added by hand."""
    stripped = (text or "").strip()
    if not stripped or stripped[-1] in ".?!":
        return False
    if (
        _INCOMPLETE_FRAGMENT_RE.search(stripped)
        or _INCOMPLETE_FRAGMENT_LEADING_RE.match(stripped)
        or _DANGLING_RELATIVE_CLAUSE_RE.search(stripped)
    ):
        return True
    lowered = stripped.lower()
    if lowered in _KNOWN_COMPLETE_SHORT_REPLIES:
        return False
    if _ID_LIKE_RE.match(stripped) or stripped.isdigit():
        return False
    # #2 applies at any length (see its own comment for why) -- checked
    # before the length gate that #3/#4 below still need.
    if _DANGLING_TRAILING_WORD_RE.search(stripped):
        return True
    words = stripped.split()
    if len(words) > 4:
        return False
    if _BARE_DETERMINER_PHRASE_RE.match(stripped):
        return True
    return bool(_LEADING_CONTINUATION_RE.match(stripped))


def combine_recent_fragments(current_text: str, preceding_texts_newest_first: list[str]) -> str:
    """Prepend as many of `preceding_texts_newest_first` (the most recent
    prior USER messages in this conversation, already fetched by the
    caller, newest first) as were themselves flagged incomplete, walking
    backward from `current_text`, and join them into one string.

    Without this, a message that only *completes* a still-open thought
    ("to do an assignment" finishing "hi i want") gets judged on its own --
    and a continuation fragment often still reads as incomplete in
    isolation (see `_LEADING_CONTINUATION_RE`), so it would wrongly extend
    the wait all over again instead of recognizing the combined thought is
    now done. Stops at the first prior message that already read as
    complete on its own -- that one already got its own real reply, so
    anything further back is unrelated history, not part of the same
    still-open thought."""
    chain = [current_text]
    for prior_text in preceding_texts_newest_first:
        if looks_like_incomplete_fragment(prior_text or ""):
            chain.insert(0, prior_text)
        else:
            break
    return " ".join(chain)


def combine_recent_fragments_with_ids(
    current_text: str, preceding_newest_first: list[tuple[str, str]]
) -> tuple[str, list[str]]:
    """Same walk-backward-while-incomplete logic as ``combine_recent_
    fragments`` above, but operating on ``(id, text)`` pairs and also
    returning the ids of whichever preceding messages were folded in.

    Callers that pass the combined text on to the LLM/support_pipeline as
    the *effective* turn (not just to size the debounce window, the original
    text-only function's only use) need to also exclude those specific rows
    from the separately-loaded conversation history, or the folded content
    would appear twice in the prompt -- once inside the combined turn, once
    again as its own history row.
    """
    chain_texts = [current_text]
    folded_ids: list[str] = []
    for msg_id, prior_text in preceding_newest_first:
        if looks_like_incomplete_fragment(prior_text or ""):
            chain_texts.insert(0, prior_text)
            folded_ids.append(msg_id)
        else:
            break
    return " ".join(chain_texts), folded_ids


def effective_debounce_window(base_window: float, text: str) -> float:
    """`base_window`, raised to at least `INCOMPLETE_FRAGMENT_WAIT_SECONDS`
    when `text` looks like an unfinished thought (see
    `looks_like_incomplete_fragment`) -- a real chance to finish typing, not
    just a couple more seconds. Never extends a disabled window
    (`base_window <= 0`, used by tests to skip debounce entirely)."""
    if base_window <= 0:
        return base_window
    if looks_like_incomplete_fragment(text):
        return max(base_window, INCOMPLETE_FRAGMENT_WAIT_SECONDS)
    return base_window


async def should_process(key: str, window_seconds: float) -> bool:
    """Register activity for `key` and report whether this call should act.

    Returns True only for the call that observes no newer registration for
    `key` after sleeping `window_seconds` — i.e. the last message in a burst,
    once the conversation has gone quiet for the full window.
    """
    async with _lock:
        generation = _generations.get(key, 0) + 1
        _generations[key] = generation

    if window_seconds > 0:
        await asyncio.sleep(window_seconds)

    async with _lock:
        if _generations.get(key) != generation:
            return False
        del _generations[key]
    return True


async def debounce(
    key: str, window_seconds: float, flush: Callable[[], Awaitable[None]]
) -> None:
    """Register activity for `key` and run `flush()` if this call wins the debounce."""
    if await should_process(key, window_seconds):
        await flush()
