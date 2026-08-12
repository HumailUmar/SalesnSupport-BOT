"""S2 "Sales Flow — Information Gathering" (DSS Sales Bot Script v2).

The script requires a specific set of facts to be on file **before any price
is quoted**, because the pricing table is keyed on them::

    Name + referral source -> University -> Degree programme
        -> Nationality (or inferred from the phone country code) -> Task name

This module owns *what is still missing and what to ask next*. It owns no
pricing, no stage transitions and no replies beyond the question text --
``support_pipeline`` remains the only place that routes.

Three rules from the script shape the whole design, and each one is the
opposite of how the pre-existing deadline gate behaves:

1. **"If client is not willing to confirm nationality or referral source --
   do not insist, proceed without it."** Those two fields are *soft*: asked
   at most once, and a non-answer marks them declined rather than starting a
   re-ask ladder. University and degree are *hard* (no pricing row without
   them) but still capped -- see :data:`MAX_INTAKE_REASKS`.

2. **"The bot never asks for the same information twice"** (BRD §04(a)
   Function 2). Every ask is latched in ``Conversation.intake_fields_asked``,
   so an unusable answer never produces the identical question again.

3. **Collection is conversational, not a form.** A client who volunteers
   three fields in one sentence ("Hi, I'm Sara from Bolton, doing my MBA")
   must have all three captured from that single message.
   :func:`capture_from_message` therefore always reads the WHOLE message
   against every still-missing field -- never just the one that was asked.
   (Same lesson as ``support_pipeline._capture_task_from_deadline_message``:
   an opportunistic capture that reads one field of a message and discards
   the rest silently loses data the client already gave.)

Nationality is deliberately the weakest of the five: ``crm_client.
detect_region_from_phone`` already derives the pricing region from the phone
number for free, so the question exists only to let a client override that
inference -- never to block a quote.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from app.mongo.documents.ai_config import AIConfig  # duck-typed at runtime so pure unit tests need no Mongo
    from app.mongo.documents.conversation import Conversation


# ── The intake fields, in the exact order the script lists them ──────────
FIELD_NAME = "name"
FIELD_REFERRAL = "referral_source"
FIELD_UNIVERSITY = "university"
FIELD_DEGREE = "degree"
FIELD_NATIONALITY = "nationality"

# Order matters: this is the order the bot asks in. Name and referral share
# a single question ("May I know your name and who referred you to us?"), so
# FIELD_REFERRAL never generates a question of its own -- it is satisfied,
# declined, or quietly dropped.
INTAKE_FIELDS: tuple[str, ...] = (
    FIELD_NAME,
    FIELD_REFERRAL,
    FIELD_UNIVERSITY,
    FIELD_DEGREE,
    FIELD_NATIONALITY,
)

# Script: "If client is not willing to confirm nationality or referral source
# -- do not insist, proceed without it." These two are asked once and then
# abandoned; the rest use the capped ladder below.
SOFT_FIELDS: frozenset[str] = frozenset({FIELD_REFERRAL, FIELD_NATIONALITY})

# Even the hard fields are capped: §4.4's "never re-ask the same question more
# than twice" applies here exactly as it does to the deadline gate. Past the
# cap the field is abandoned (not escalated) -- a missing university degrades
# the pricing lookup to the "Any University" wildcard row, which is a worse
# quote but still a quote, whereas escalating would hand a human a lead that
# only needed a price.
MAX_INTAKE_REASKS = 2

# Which Conversation attribute each field is stored on.
FIELD_ATTRS: dict[str, str] = {
    FIELD_NAME: "client_name",
    FIELD_REFERRAL: "referral_source",
    FIELD_UNIVERSITY: "client_university",
    FIELD_DEGREE: "client_degree",
    FIELD_NATIONALITY: "client_nationality",
}

# The "client declined to say" latch for the soft fields.
DECLINED_ATTRS: dict[str, str] = {
    FIELD_REFERRAL: "referral_source_declined",
    FIELD_NATIONALITY: "client_nationality_declined",
}

# ── Question text (script wording, verbatim where the script gives it) ───
QUESTION_NAME_AND_REFERRAL = "May I know your name and who referred you to us?"
QUESTION_UNIVERSITY = "Which university are you studying at?"
QUESTION_DEGREE = "And which degree programme are you on?"
QUESTION_NATIONALITY = "May I know your nationality? It helps me apply the correct pricing for you."

QUESTIONS: dict[str, str] = {
    FIELD_NAME: QUESTION_NAME_AND_REFERRAL,
    FIELD_UNIVERSITY: QUESTION_UNIVERSITY,
    FIELD_DEGREE: QUESTION_DEGREE,
    FIELD_NATIONALITY: QUESTION_NATIONALITY,
}


# ══ Detectors ════════════════════════════════════════════════════════════
# All deliberately conservative: a miss costs one more turn of conversation,
# a false positive writes garbage into a pricing key. Every one of these is a
# *capture* helper -- none of them decides routing.

# Filler that must never be stored as an answer to anything. A bare "no" /
# "idk" / "does it matter" is a DECLINE, not a value.
_NON_ANSWERS = {
    "no", "nope", "nah", "none", "n/a", "na", "skip", "later", "idk",
    "i dont know", "i don't know", "dont know", "don't know", "not sure",
    "no idea", "why", "why do you need that", "does it matter", "whatever",
    "prefer not to say", "rather not say", "none of your business", "private",
    "not telling", "no comment", "-", "--", "?",
}


def _clean(text: str) -> str:
    return " ".join((text or "").strip().split())


# "I already told you" and friends. These are the client COMPLAINING that
# they have answered, never an answer -- and a live transcript shows exactly
# what happens without this: "i already told" was stored as the university
# and "i already told you" as the degree, so the sidebar read
# `Ahmad · i already told · i already told you · UAE` and the pricing lookup
# was keyed on a complaint.
#
# Matched as a PATTERN rather than by membership, because the phrasing is
# open-ended ("i already told u", "as i mentioned above", "i said that
# earlier"). The cost of a false positive is one more turn of conversation;
# the cost of a miss is a garbage value in a pricing key.
_ALREADY_ANSWERED_RE = re.compile(
    r"\b(?:i\s+)?(?:already\s+)?(?:told|said|mentioned|gave|answered|wrote|typed)\b"
    r"[^.!?]{0,25}\b(?:you|u|already|before|earlier|above|twice|again|that|it|this)\b"
    r"|\bi\s+already\s+(?:told|said|mentioned|gave|answered)\b"
    r"|\bas\s+(?:i\s+)?(?:said|mentioned|told)\b"
    r"|\b(?:same|as)\s+(?:as\s+)?(?:above|before|earlier)\b"
    r"|\b(?:check|see|read|look\s+at)\s+(?:my\s+)?(?:above|previous|first|earlier|last)\b"
    r"|\byou\s+(?:already\s+)?(?:have|know|asked)\s+(?:it|that|this|me)\b",
    re.IGNORECASE,
)


# Words that are part of the complaint itself. What remains after removing
# them is the client's actual content, if any.
_COMPLAINT_FILLER = {
    "i", "already", "told", "tell", "said", "say", "mentioned", "gave", "give",
    "answered", "answer", "wrote", "typed", "you", "u", "before", "earlier",
    "above", "twice", "again", "that", "it", "this", "these", "as", "same",
    "check", "see", "read", "look", "at", "my", "previous", "first", "last",
    "have", "has", "know", "knows", "asked", "ask", "me", "but", "well", "ok",
    "okay", "and", "the", "a", "an", "is", "was", "are", "in", "to", "just",
    "literally", "like", "so", "did", "do", "does", "don", "t", "s",
}


def looks_like_already_answered(text: str) -> bool:
    """The client is saying "I've told you this already" AND NOTHING ELSE.

    Storing a bare complaint as the answer is worse than not capturing at all:
    it puts a complaint into a field the pricing lookup reads, and it stops the
    bot ever asking again.

    But a client who repeats themselves *while* complaining has still answered.
    Live transcript: **"i told you strategic management 20 pages"** was
    discarded whole, so the task stayed unknown, the bot asked a third time,
    and the client had to type "strategic management" alone before it would
    quote. The complaint words are removed and what is left decides: content
    remaining means it is an answer, nothing remaining means it is a complaint.
    """
    if not _ALREADY_ANSWERED_RE.search(text or ""):
        return False
    remainder = [
        word
        for word in re.findall(r"[A-Za-z0-9']+", text or "")
        if word.lower().strip("'") not in _COMPLAINT_FILLER
    ]
    return not remainder


# The client saying they are NOT a student / not at a university. This is a
# meaningful signal (skip university + degree), never a university value --
# a live bug stored "Not Studing At University" in the university field, then
# asked for the degree anyway. Targeted constructions rather than a broad
# "negation near a study word" window, so "I'm not sure which university" (the
# client being unsure) does NOT trigger it. ``stud\w+`` absorbs the common
# "studing" typo alongside "student"/"studying"/"studies".
_NOT_A_STUDENT_RE = re.compile(
    r"\b(?:i\s+)?(?:am\s+|i'?m\s+|i\s+)?not\s+(?:a\s+|currently\s+|really\s+|even\s+)?"
    r"(?:stud\w+|enroll\w+|a\s+student|in\s+(?:uni|university|college)|at\s+(?:uni|university|college))\b"
    r"|\b(?:i\s+)?(?:don'?t|dont|do\s+not)\s+(?:stud\w+|go\s+to\s+(?:uni|university|college))\b"
    r"|\bno\s+(?:university|uni|college|degree|programme|program)\b"
    r"|\bnot\s+a\s+student\b"
    r"|\bi'?m\s+not\s+(?:in|at)\s+(?:uni|university|college|school)\b",
    re.IGNORECASE,
)


def looks_like_not_a_student(text: str) -> bool:
    """The client is telling us they have no university/degree -- not naming
    one. Used to SKIP those two questions and to keep the phrase out of the
    university field."""
    return bool(_NOT_A_STUDENT_RE.search(text or ""))


def looks_like_non_answer(text: str) -> bool:
    """A reply that answers nothing -- refusal, deflection, filler, or a
    complaint that the question was already answered.

    Whole-message set membership for the fixed phrases (same shape as
    ``negotiation_service.DEFAULT_DECLINE_SIGNALS`` and
    ``support_pipeline._detect_gratitude_or_closing``), never substring
    matching: "no" is a refusal, but "Nottingham Trent" starts with "no" and
    is a university. The "already answered" family is open-ended, so it gets
    a pattern instead.
    """
    lowered = _clean(text).lower().rstrip(".!?")
    if not lowered:
        return True
    if lowered in _NON_ANSWERS:
        return True
    return looks_like_already_answered(lowered)


# ── Name ────────────────────────────────────────────────────────────────
_NAME_INTRO_RE = re.compile(
    r"\b(?:i'm|i’m|i\s+am|my\s+name\s+is|this\s+is|it'?s|names?\s*[:\-]|call\s+me)\s+"
    r"([A-Z][a-z'\-]{1,20}(?:\s+[A-Z][a-z'\-]{1,20}){0,2})",
    re.IGNORECASE,
)

# Words that follow "I'm ..." but are states, not names ("i'm interested",
# "i am from dubai"). Without this "I'm interested" stores the name "Interested".
_NAME_STOPWORDS = {
    "interested", "looking", "from", "doing", "studying", "here", "good",
    "fine", "ok", "okay", "not", "just", "still", "already", "a", "an",
    "the", "in", "at", "on", "sorry", "sure", "new", "back", "asking",
    "wondering", "trying", "planning", "thinking", "working", "based",
    "confused", "busy", "free", "available", "ready", "done", "waiting",
    # Connectives that join the name to the OTHER half of the shared
    # name+referral question. `_NAME_INTRO_RE` takes up to three words and
    # stops at the first stopword, so without these "I am Moiz and a friend
    # referred me" was stored as the name **"Moiz And"** -- the conjunction
    # swallowed into a pricing-adjacent client field. No real name has a bare
    # connective as its second word.
    "and", "but", "or", "with", "my", "our", "who", "&",
}


def detect_name(text: str) -> str | None:
    """A personal name the client states about themselves.

    Requires an explicit self-introduction ("I'm Sara", "my name is Ahmed").
    A bare capitalised word is NOT taken as a name -- it is far more often a
    university, a month, or a task ("Bolton", "Marketing").
    """
    match = _NAME_INTRO_RE.search(text or "")
    if not match:
        return None
    words = _clean(match.group(1)).split()
    if not words or words[0].lower() in _NAME_STOPWORDS:
        return None
    # The pattern allows up to three words so full names survive ("Ahmed
    # Khan"), but it is compiled IGNORECASE -- which defeats the `[A-Z]`
    # meant to restrict it to capitalised words. "I'm Sara from the
    # University of Bolton" therefore captured "Sara From The". Keep words
    # only until the first non-name word: a name never contains one, and a
    # sentence continuing past the name always starts with one.
    kept: list[str] = []
    for word in words:
        if word.lower() in _NAME_STOPWORDS:
            break
        kept.append(word)
    return " ".join(kept).title() if kept else None


# ── Referral source ─────────────────────────────────────────────────────
_REFERRAL_RE = re.compile(
    r"\b(?:referred\s+by|referral\s+(?:from|by)|recommended\s+by|heard\s+(?:about\s+you\s+)?(?:from|through|via)|"
    r"found\s+you\s+(?:on|through|via)|came\s+(?:from|through|via)|through)\s+"
    r"([A-Za-z0-9][\w'\-. ]{1,40})",
    re.IGNORECASE,
)

# Channels a client names as a referral source without any lead-in phrase.
_REFERRAL_CHANNELS = (
    "instagram", "facebook", "whatsapp", "google", "tiktok", "snapchat",
    "linkedin", "twitter", "youtube", "friend", "classmate", "colleague",
    "brother", "sister", "cousin", "senior", "batchmate", "roommate",
    "word of mouth", "advertisement", "advert", "ad", "website",
)


def detect_referral_source(text: str) -> str | None:
    """Who or what sent the client to us. Free text -- never validated
    against a list, because the answer is genuinely open-ended."""
    cleaned = _clean(text)
    if not cleaned or looks_like_non_answer(cleaned):
        return None
    match = _REFERRAL_RE.search(cleaned)
    if match:
        value = _clean(match.group(1)).rstrip(".,")
        # "heard about you from a classmate" -> "classmate", not "a classmate".
        value = re.sub(r"^(?:a|an|the|my|our)\s+", "", value, flags=re.IGNORECASE)
        return value[:60] or None
    lowered = cleaned.lower()
    for channel in _REFERRAL_CHANNELS:
        if re.search(rf"\b{re.escape(channel)}\b", lowered):
            return channel
    return None


# ── University ──────────────────────────────────────────────────────────
_UNIVERSITY_OF_RE = re.compile(
    r"\b(university\s+of\s+[\w'\-]+(?:\s+[\w'\-]+)?)\b", re.IGNORECASE
)
# The positive "this IS an institution" signal, used by
# `_plausible_answer_for` to override its negative tests. Deliberately just
# the institution nouns -- it answers "is this a university name?", not "which
# university is it?" (that is `_UNIVERSITY_RE`'s job, and it needs the
# surrounding name to do it).
_UNIVERSITY_WORD_RE = re.compile(
    r"\b(?:universit(?:y|ies|i)|college|institute|institution|polytechnic"
    r"|academy|school\s+of|uni)\b",
    re.IGNORECASE,
)
_UNIVERSITY_RE = re.compile(
    r"\b((?:university\s+of\s+[\w'\-]+(?:\s+[\w'\-]+)?)"
    r"|(?:[\w'\-]+(?:\s+[\w'\-]+){0,3}\s+(?:university|college|institute|school\s+of\s+\w+)))\b",
    re.IGNORECASE,
)

# Universities and abbreviations from the script's covered list (S3
# "Universities & Programmes Covered in Pricing Table") that carry no
# "University"/"College" token, so the generic pattern above cannot see them.
# This is a RECOGNITION aid only -- pricing still resolves the row through
# `crm_client.match_pricing_rule`'s own ladder, so a name missing here costs
# one clarifying turn, never a wrong price.
_KNOWN_UNIVERSITY_TOKENS = (
    "aru", "anglia ruskin", "uclan", "central lancashire", "sussex",
    "bolton", "essex", "leicester", "derby", "sunderland", "exceed",
    "university of law", "uol", "university of europe", "uoe", "cardiff met",
)

# Lead-in / filler words a client types before naming their university:
# "I'm studying at Coventry University", "I study at ...", "it's ...".
# The generic "<up to four words> university" branch below otherwise swallows
# these as part of the name, so "I'm studying at Coventry University" was
# stored verbatim as the university (live bug). Trimmed from the FRONT only --
# the trailing "University"/"College" token is part of the real name.
_UNIVERSITY_LEADIN_STOPWORDS = frozenset({
    "i", "im", "i'm", "i’m", "am", "my", "me", "we", "at", "the", "a", "an",
    "in", "on", "to", "from", "for", "of", "study", "studying", "studies",
    "studied", "doing", "do", "enrolled", "enroll", "attend", "attending",
    "go", "going", "goes", "went", "currently", "presently", "based",
    "student", "its", "it's", "it’s", "this", "that", "here", "now", "at.",
})
_INSTITUTION_WORDS = frozenset({"university", "college", "institute", "school"})


def _trim_university_leadin(raw: str) -> str | None:
    """Strip lead-in/filler words the generic pattern captured before the real
    university name. Front only, and ``None`` if nothing but the bare
    institution word survives ("University" with no name is not a value)."""
    words = _clean(raw).split()
    while words and words[0].lower().strip(".,'’") in _UNIVERSITY_LEADIN_STOPWORDS:
        words.pop(0)
    if not words:
        return None
    if len(words) == 1 and words[0].lower().strip(".,'’") in _INSTITUTION_WORDS:
        return None
    return " ".join(words).title()[:80]


def detect_university(text: str) -> str | None:
    cleaned = _clean(text)
    if not cleaned or looks_like_non_answer(cleaned):
        return None
    # "I'm not studying at university" is not a university -- it is the client
    # telling us they have none. Storing the negation as the value was a live
    # bug ("Not Studing At University"). The pipeline reads this same signal
    # to skip the university/degree questions.
    if looks_like_not_a_student(cleaned):
        return None
    # Checked FIRST, and separately: a regex alternation cannot express this
    # priority, because the leftmost match wins regardless of branch order --
    # "I study at the University of Bolton" matched the generic
    # "<up to four words> university" branch starting at "I", yielding
    # "I Study At The University".
    named = _UNIVERSITY_OF_RE.search(cleaned)
    if named:
        return _clean(named.group(1)).title()[:80]
    match = _UNIVERSITY_RE.search(cleaned)
    if match:
        # Trim any lead-in words the greedy "<up to four words> university"
        # branch captured ("I'm studying at Coventry University" -> "Coventry
        # University"). Generalises to any university name -- nothing here is
        # hardcoded to a specific institution.
        return _trim_university_leadin(match.group(1))
    lowered = cleaned.lower()
    for token in _KNOWN_UNIVERSITY_TOKENS:
        if re.search(rf"\b{re.escape(token)}\b", lowered):
            # Return the client's own words for the matched span, not the
            # lookup token -- "ARU" and "Anglia Ruskin" are both valid inputs
            # to the pricing matcher's abbreviation ladder.
            return token.upper() if len(token) <= 4 else token.title()
    return None


# University of Europe is the ONLY semester-priced university (S2/S3), so it
# gets its own explicit detector rather than a string comparison at the call
# site that would miss "UoE" or "Uni of Europe".
_UOE_RE = re.compile(r"\b(?:university\s+of\s+europe|uni\s+of\s+europe|uoe)\b", re.IGNORECASE)


def is_university_of_europe(value: str | None) -> bool:
    return bool(value and _UOE_RE.search(value))


_UOE_LEVEL_RE = re.compile(
    r"\b(bachelors?|bachelor'?s|undergrad(?:uate)?|ba|bsc|masters?|master'?s|postgrad(?:uate)?|ma|msc|mba)\b",
    re.IGNORECASE,
)
_UOE_MASTERS_TOKENS = {
    "master", "masters", "master's", "postgrad", "postgraduate", "ma", "msc", "mba",
}


def detect_uoe_programme_level(text: str) -> str | None:
    """"Are you on a Bachelors or Masters programme?" -> "bachelors" |
    "masters"."""
    match = _UOE_LEVEL_RE.search(text or "")
    if not match:
        return None
    token = match.group(1).lower()
    return "masters" if token in _UOE_MASTERS_TOKENS else "bachelors"


# ── Degree programme ────────────────────────────────────────────────────
# ``bs``/``ms`` (and ``bs cs``, ``ms se`` style) are the common shorthand at
# FAST and other South-Asian universities for BS/MS degrees -- without them a
# client answering the degree question with "bs" wasn't recognised and got
# re-asked. Word-boundaried, so "bsc"/"msc" still match their own longer
# alternative (the "c" blocks the "bs"/"ms" boundary).
_DEGREE_ABBREV_RE = re.compile(
    r"\b(mba|dba|bba|phd|ma|msc|mres|mphil|ba|bsc|bs|ms|beng|meng|llb|llm|bcom|mcom|hnd|btec)\b",
    re.IGNORECASE,
)
# Where a degree phrase stops: sentence punctuation, a BRACKET, a
# conjunction, or the start of a new first-person clause.
#
# Brackets matter because the commonest way a document writes a degree is
# "Master of Research (MRes)" -- the abbreviation regex matches inside the
# parentheses, so the tail after it is ")" alone. Without a boundary here (and
# the bracket characters in the strip sets below) that closing paren survived
# as the "subject" and the stored degree became **"MRES )"** -- a pricing key
# with a stray bracket in it, live.
_DEGREE_TAIL_BOUNDARY_RE = re.compile(
    r"[,.;:!?()\[\]{}]|\band\b|\bi\s*['’]?\s*m\b|\bi\s+am\b|\bmy\b", re.IGNORECASE
)
_DEGREE_PHRASE_RE = re.compile(
    r"\b(?:doing|studying|enrolled\s+in|on|in)\s+(?:an?\s+|my\s+|the\s+)?"
    r"((?:bachelors?|masters?|doctorate|diploma|foundation)(?:\s+(?:degree|programme|program))?"
    r"(?:\s+in\s+[\w'\-]+(?:\s+[\w'\-]+){0,3})?)",
    re.IGNORECASE,
)


# Task-type nouns that turn a "DBA"/"MBA"/"PhD" into a TASK label rather than
# the client's own degree ("a DBA task", "MBA dissertation", "DBA thesis").
_TASK_TYPE_NOUNS = frozenset({
    "task", "thesis", "dissertation", "assignment", "project", "report",
    "paper", "essay", "coursework", "proposal",
})


def _abbrev_names_the_task(text: str, match: "re.Match[str]") -> bool:
    """True when the matched degree abbreviation is naming the TASK, not the
    client's programme -- i.e. a task-type noun sits right next to it ("i have a
    dba task", "dba thesis"). Live issue: "i have a dba task" captured
    degree=DBA and the degree question was then skipped."""
    lowered = text.lower()
    before = re.findall(r"[a-z]+", lowered[:match.start()])[-2:]
    after = re.findall(r"[a-z]+", lowered[match.end():])[:2]
    return any(tok in _TASK_TYPE_NOUNS for tok in (*before, *after))


def detect_degree(text: str) -> str | None:
    cleaned = _clean(text)
    if not cleaned or looks_like_non_answer(cleaned):
        return None
    match = _DEGREE_ABBREV_RE.search(cleaned)
    if match:
        # "DBA"/"MBA"/"PhD" naming the TASK ("a dba task", "mba dissertation")
        # is not the client's degree -- leave it unset so intake still asks.
        if _abbrev_names_the_task(cleaned, match):
            return None
        abbrev = match.group(1).upper()
        # Keep any subject that follows ("MSc Healthcare"), since the pricing
        # table's rows are degree+subject ("MSc Healthcare ARU").
        # Cut at the first clause boundary BEFORE taking words: the subject
        # belongs to this degree phrase only. "MBA, I'm Emirati. My friend
        # referred me" used to yield the degree "MBA I'M Emirati. My",
        # because the tail was word-sliced without ever looking for the end
        # of the clause.
        tail = _DEGREE_TAIL_BOUNDARY_RE.split(cleaned[match.end():], maxsplit=1)[0]
        tail = tail.strip(" ,-–—.!?()[]{}")
        subject = " ".join(tail.split()[:3]) if tail else ""
        subject = re.sub(r"\b(?:at|from|in)\b.*$", "", subject, flags=re.IGNORECASE).strip()
        # Trailing sentence punctuation is not part of the subject ("doing an
        # MBA." must not become "Mba ."), and the abbreviation stays UPPER --
        # title-casing the whole string turned "MBA" into "Mba".
        subject = subject.strip(" ,.;:!?-()[]{}").title()
        return f"{abbrev} {subject}".strip() if subject else abbrev
    phrase = _DEGREE_PHRASE_RE.search(cleaned)
    if phrase:
        return _clean(phrase.group(1)).title()[:60]
    return None


# ── Nationality ─────────────────────────────────────────────────────────
# Only used to pick the UAE vs International pricing sheet, and only as an
# override for the phone-number inference -- so this recognises the UAE case
# precisely and everything else generically.
_UAE_NATIONALITY_RE = re.compile(
    r"\b(?:uae|u\.a\.e|emirati|emirates|dubai|abu\s*dhabi|sharjah|ajman|"
    r"fujairah|ras\s+al\s+khaimah|umm\s+al\s+quwain|local)\b",
    re.IGNORECASE,
)
_NATIONALITY_PHRASE_RE = re.compile(
    r"\b(?:i'?m|i\s+am|from|nationality\s*(?:is)?\s*[:\-]?|based\s+in|living\s+in|citizen\s+of)\s+"
    r"([A-Za-z][\w'\-]{2,20}(?:\s+[A-Za-z][\w'\-]{2,20}){0,2})",
    re.IGNORECASE,
)


def detect_nationality(text: str) -> str | None:
    cleaned = _clean(text)
    if not cleaned or looks_like_non_answer(cleaned):
        return None
    if _UAE_NATIONALITY_RE.search(cleaned):
        return "UAE"
    for match in _NATIONALITY_PHRASE_RE.finditer(cleaned):
        words = _clean(match.group(1)).split()
        # "I'm from India": the "i'm" branch wins (leftmost match) and
        # captures "from India". The lead-in word is part of the phrase, not
        # part of the answer -- TRIM it rather than rejecting the message,
        # because finditer will not offer an overlapping second match at
        # "from", so skipping loses the answer entirely.
        while words and words[0].lower() in _NAME_STOPWORDS:
            words.pop(0)
        if not words:
            continue
        return " ".join(words).title()[:40]
    # A bare one-or-two-word reply ("Indian", "Pakistani") IS a nationality
    # answer -- but only when the nationality question is the one on the
    # table, which this function cannot know. That case is handled by
    # `capture_from_message`'s `_bare_answer` path, which fires only for the
    # pending field. Claiming it here instead made every short answer a
    # nationality: "MBA" (the answer to the DEGREE question) was filed as the
    # client's nationality, which then picked a pricing sheet off a degree
    # abbreviation and silently ended intake one question early.
    return None


def nationality_to_region(nationality: str | None) -> str | None:
    """Map a stated nationality onto the strict ``client_region`` enum the
    pricing table is keyed on. ``None`` means "no opinion" -- never a guess,
    so the phone-number inference stays in charge (S2: "If nationality not
    confirmed -- check client phone number country code")."""
    if not nationality:
        return None
    return "UAE" if _UAE_NATIONALITY_RE.search(nationality) else "International"


# ══ State machine ════════════════════════════════════════════════════════

def _asked(conversation: "Conversation") -> list[str]:
    return list(getattr(conversation, "intake_fields_asked", None) or [])


def _mark_asked(conversation: "Conversation", field: str) -> None:
    """Append unconditionally -- this list is a TALLY, not a set.

    It previously deduplicated, which silently disabled the re-ask cap in
    :func:`is_satisfied`: ``asked.count(field)`` could never exceed 1, so a
    hard field with an unusable answer would be asked forever.
    """
    asked = _asked(conversation)
    asked.append(field)
    conversation.intake_fields_asked = asked


def field_value(conversation: "Conversation", field: str) -> str | None:
    return getattr(conversation, FIELD_ATTRS[field], None)


def _is_declined(conversation: "Conversation", field: str) -> bool:
    attr = DECLINED_ATTRS.get(field)
    return bool(attr and getattr(conversation, attr, False))


def is_satisfied(conversation: "Conversation", field: str) -> bool:
    """A field is done when it has a value, the client declined it, or it has
    already been asked as many times as the script allows."""
    if field_value(conversation, field):
        return True
    if _is_declined(conversation, field):
        return True
    asked = _asked(conversation)
    if field in SOFT_FIELDS:
        # Asked once, never insisted upon -- but NOT already "done" while it
        # is still the open question. Returning True as soon as the question
        # had been asked meant the client's actual answer arrived at a gate
        # that had already moved on: the reply was never attributed, and a
        # refusal was never recorded as a refusal.
        return field in asked and getattr(conversation, "pending_intake_field", None) != field
    return asked.count(field) > MAX_INTAKE_REASKS


def capture_from_message(conversation: "Conversation", message_text: str) -> list[str]:
    """Read the WHOLE message against every still-missing intake field.

    Returns the field names actually captured. Never overwrites a value that
    is already on file -- the client's first answer wins, and a correction is
    a separate, explicit flow (they say "actually it's Bolton"), not a silent
    re-capture from an unrelated sentence.

    This is the "opportunistic captures must take the whole message, not one
    field of it" rule: a client answering "Sara, my friend told me, I'm at
    Bolton doing an MBA" must have four fields captured from one turn, not
    just the one that was asked.
    """
    if not (message_text or "").strip():
        return []

    captured: list[str] = []
    pending = getattr(conversation, "pending_intake_field", None)

    # "I'm not a student" / "I don't study at uni": a fact about the client,
    # captured like any other. Read by `next_missing_field` to skip the
    # university and degree questions and go straight to task + deadline.
    # Latched once True -- naming a task later ("my thesis") must not flip it
    # back, and this never fires on a positive "I study at ..." statement.
    if not getattr(conversation, "client_not_student", False) and looks_like_not_a_student(message_text):
        conversation.client_not_student = True
        logger.info(
            "sales_intake_not_a_student conversation_id={}", getattr(conversation, "id", None),
        )

    detectors = (
        (FIELD_NAME, detect_name),
        (FIELD_REFERRAL, detect_referral_source),
        (FIELD_UNIVERSITY, detect_university),
        (FIELD_DEGREE, detect_degree),
        (FIELD_NATIONALITY, detect_nationality),
    )

    # ── Pass 1: the SPECIFIC detectors, for every missing field ──────────
    # These recognise a value by its own shape ("MBA" is a degree, "Emirati"
    # is a nationality) and are the only ones allowed to claim a value on
    # evidence. Run to completion BEFORE the bare-answer fallback below, so
    # the fallback can see what has already been claimed -- previously the
    # fallback ran per-field mid-loop, and because `degree` is checked before
    # `nationality`, a client answering the degree question with "Emirati"
    # had it stored as their DEGREE by the fallback and as their nationality
    # by the detector one iteration later. One wrong answer, two corrupted
    # fields, and intake ended a question early.
    for field, detector in detectors:
        if field_value(conversation, field):
            continue
        value = detector(message_text)
        if value and field == FIELD_NATIONALITY:
            # "I'm Sara" satisfies the nationality phrase pattern just as
            # well as it satisfies the name pattern, and the name detector
            # is the more specific of the two -- so a value that IS the
            # name just captured from this same message is not a
            # nationality. Filing "Sara" as a nationality would then pick a
            # pricing sheet off a person's first name.
            if value.strip().lower() == (conversation.client_name or "").strip().lower():
                value = None
        if value:
            setattr(conversation, FIELD_ATTRS[field], value)
            captured.append(field)

    # ── Pass 2: the bare-answer fallback, for the PENDING question only ──
    # A client answering the open question with a value no generic detector
    # can parse ("Bolton", "Sara") is still answering it, so attribute the
    # reply to that question rather than throwing it away.
    #
    # Two things must be true first, and both are what was missing:
    #   * the pending field is still empty after pass 1, and
    #   * no OTHER field claimed this same message on evidence.
    # If another field claimed it, the client answered a different question
    # than the one asked -- their answer is kept where it belongs and the
    # pending question is asked again, rather than the same text being filed
    # under both.
    # `claimed_by_others` is what actually implements the second condition
    # above. It used to be written as `pending not in captured`, which tests
    # whether the PENDING field was filled -- not whether a different one
    # claimed the message, which is the thing that makes the fallback unsafe.
    # Live transcript: the name question was open, the client replied
    # **"FAST University"**, `detect_university` correctly claimed it on
    # evidence in pass 1, and the fallback then ALSO stored it as
    # `client_name = "Fast University"`. The same string in two fields, and
    # the name question closed by a message that was never a name.
    claimed_by_others = [f for f in captured if f != pending]
    if (
        pending
        and pending not in captured
        and not field_value(conversation, pending)
        and not claimed_by_others
        and _plausible_answer_for(message_text, pending)
    ):
        value = _bare_answer(message_text, pending)
        if value:
            setattr(conversation, FIELD_ATTRS[pending], value)
            captured.append(pending)
    elif (
        pending
        and pending not in captured
        and not field_value(conversation, pending)
        and claimed_by_others
        and pending == FIELD_NAME
        and FIELD_REFERRAL in claimed_by_others
    ):
        # ── "Moiz, my friend referred me" ────────────────────────────────
        # The one case where another field claiming the message does NOT mean
        # the client answered a different question: name and referral share a
        # single question ("May I know your name and who referred you to
        # us?"), so a message answering BOTH is the expected reply, not a
        # mix-up. `detect_name` needs an explicit self-introduction ("I'm
        # Moiz"), and the bare-answer path rejects the whole sentence as too
        # long -- so a client who answered exactly what was asked was told
        # "Apologies for repeating myself" and asked again.
        #
        # Safe precisely because the referral detector already accounted for
        # the rest of the sentence: whatever leads it is the name.
        value = _leading_name(message_text)
        if value:
            conversation.client_name = value
            captured.append(FIELD_NAME)
    elif pending and pending not in captured and not field_value(conversation, pending):
        logger.info(
            "sales_intake_answer_rejected conversation_id={} pending={} "
            "reason=answers_a_different_question claimed={}",
            getattr(conversation, "id", None), pending, claimed_by_others,
        )

    if captured:
        logger.info(
            "sales_intake_captured conversation_id={} fields={}",
            getattr(conversation, "id", None), captured,
        )
        if pending in captured:
            conversation.pending_intake_field = None
            conversation.sales_reask_count = 0
    return captured


# A bare answer must still look like an answer: short, wordy, not a question,
# not filler. Longer than this and it is almost certainly the client talking
# about their task instead of answering the intake question.
_MAX_BARE_ANSWER_WORDS = 6


# Words that ARE a degree programme. A bare reply to "which degree programme
# are you on?" has to look like one -- the point of the check is that
# "Emirati" does not, and neither does "yes", "2500 words" or a university
# name. Deliberately generous about the subject that follows ("Business
# Management" is a real programme name), because the cost of being wrong is
# asymmetric: a rejected good answer costs one extra turn, an accepted bad
# one becomes a pricing key.
_DEGREE_WORD_RE = re.compile(
    r"\b(?:mba|dba|bba|phd|ma|msc|mres|mphil|ba|bsc|bs|ms|beng|meng|llb|llm|bcom|mcom|hnd|btec"
    r"|bachelors?|bachelor'?s|masters?|master'?s|doctorate|diploma|foundation"
    r"|undergrad(?:uate)?|postgrad(?:uate)?|degree|programme|program|honours|honors"
    # Compound degree codes -- "BSCS", "BSSE", "BSIT", "MSCS", "BSEE", "B.S.",
    # "BTech", "MTech". The fixed list above only had the bare levels, so a
    # client answering "bscs" was re-asked their degree in a loop: the answer
    # failed `_plausible_answer_for`, nothing was stored, and the question
    # came round again. The `[bm]` + `s` stem is what makes this unambiguous
    # -- it is not a shape any nationality or task subject takes.
    r"|[bm]\.?s\.?[a-z]{0,4}"
    r"|[bm]\.?tech|[bm]\.?ed|[bm]\.?arch|[bm]\.?pharm|bds|mbbs|md"
    # Named programmes a client may answer with instead of a level.
    r"|engineering|computing|computer\s+science|sciences?|studies|technology)\b",
    re.IGNORECASE,
)


def _plausible_answer_for(message_text: str, field: str) -> bool:
    """Does this reply actually look like a value for ``field``?

    The bare-answer fallback used to accept ANY short reply as the pending
    field's value. That is how a client answering *"And which degree
    programme are you on?"* with **"Emirati"** had it stored as their degree
    -- and, one detector later, as their nationality too. One wrong answer,
    two corrupted fields, and the pricing lookup then ran with a nationality
    in the degree column.

    So each shaped field gets a positive test, and the asymmetry is
    deliberate: rejecting a good answer costs one extra turn, accepting a
    bad one becomes a pricing key. Where a field has no recognisable shape
    (a university can be called anything), the test is instead that a
    *different* field does not claim the message outright.
    """
    cleaned = _clean(message_text)
    if not cleaned:
        return False

    if field == FIELD_DEGREE:
        # Must name a degree or a programme. Generous about what follows
        # ("Bachelors in Business", "BSc Business Management") -- the check
        # is only that a degree word is present at all.
        return bool(_DEGREE_WORD_RE.search(cleaned))

    if field == FIELD_NATIONALITY:
        # One or two alphabetic words ("Indian", "Saudi Arabian"). A degree
        # abbreviation answering the nationality question is not one.
        words = cleaned.rstrip(".!?").split()
        if not 1 <= len(words) <= 2:
            return False
        if _DEGREE_ABBREV_RE.search(cleaned):
            return False
        return all(w.replace("'", "").replace("-", "").isalpha() for w in words)

    if field == FIELD_UNIVERSITY:
        # A university name is mostly open-ended, so the test is largely
        # negative: rule out a reply that plainly answers a DIFFERENT question
        # ("Emirati" or "MBA" typed at the university prompt), or the client
        # saying they have no university at all ("I'm not a student").
        #
        # But there IS one positive signal, and it has to win: a value
        # containing "university"/"college"/"institute" is a university, full
        # stop. Without this, the negative tests reject real institutions
        # whose names contain a PLACE -- `detect_nationality` reads "Dubai"
        # anywhere in a string and returns "UAE", so **"Middlesex University
        # Dubai"** was refused as implausible and the bot asked for a
        # university the client had already given (live, from an uploaded
        # brief; a client typing it would have hit exactly the same wall).
        # The nationality check is meant to catch a BARE nationality, not a
        # place name inside a longer institution name.
        if _UNIVERSITY_WORD_RE.search(cleaned):
            return not looks_like_not_a_student(cleaned)
        if detect_nationality(cleaned) or _DEGREE_ABBREV_RE.search(cleaned):
            return False
        if looks_like_not_a_student(cleaned):
            return False
        # A genuine, unrelated question ("what is today weather") is not how
        # anyone states a university -- see `_looks_like_question`'s own
        # comment for the live incident this closes.
        if _looks_like_question(cleaned):
            return False
        return True

    return True


def _leading_name(message_text: str) -> str | None:
    """The client's name from the front of a combined name+referral answer.

    Only ever called when the referral detector has already claimed the rest
    of the message, so this is not a general name guesser -- it takes the
    fragment before the first separator ("Moiz, my friend referred me" ->
    "Moiz"; "Sara - google" -> "Sara") and applies the same one-or-two
    alphabetic words test `_bare_answer` uses for a bare name.

    Returns ``None`` rather than guessing when the leading fragment is not
    name-shaped -- "a friend referred me" leads with a stopword, and "google"
    alone is the referral with no name in front of it, both of which must ask
    the name question again instead of inventing an answer.
    """
    cleaned = _clean(message_text)
    if not cleaned:
        return None
    # Split on the separators that actually appear between the two halves of
    # this answer. Not whitespace: a name can be two words.
    head = re.split(r"[,;:\-–—/|]|\band\b|\bfrom\b|\bmy\b|\bvia\b", cleaned, maxsplit=1)[0]
    head = _clean(head).rstrip(".!?")
    if not head or looks_like_non_answer(head):
        return None
    words = head.split()
    if not 1 <= len(words) <= 2:
        return None
    if not all(w.replace("'", "").replace("-", "").isalpha() for w in words):
        return None
    if words[0].lower() in _NAME_STOPWORDS:
        return None
    # A bare referral channel ("google", "instagram") is the answer to the
    # OTHER half of the question, not a name.
    if any(w.lower() in _REFERRAL_CHANNELS for w in words):
        return None
    return head.title()[:80]


def _bare_answer(message_text: str, field: str) -> str | None:
    cleaned = _clean(message_text).rstrip(".!?")
    if not cleaned or looks_like_non_answer(cleaned):
        return None
    if "?" in message_text:
        return None
    words = cleaned.split()
    if len(words) > _MAX_BARE_ANSWER_WORDS:
        return None
    if field == FIELD_NAME:
        # Names only: letters, one or two words, and not a stopword.
        if len(words) > 2 or not all(w.replace("'", "").replace("-", "").isalpha() for w in words):
            return None
        if words[0].lower() in _NAME_STOPWORDS:
            return None
        return cleaned.title()
    return cleaned[:80]


def mark_declined(conversation: "Conversation", field: str) -> bool:
    """Record that the client won't answer a SOFT field. Hard fields have no
    declined state -- they fall out through the re-ask cap instead."""
    attr = DECLINED_ATTRS.get(field)
    if not attr:
        return False
    setattr(conversation, attr, True)
    if getattr(conversation, "pending_intake_field", None) == field:
        conversation.pending_intake_field = None
    logger.info(
        "sales_intake_declined conversation_id={} field={}",
        getattr(conversation, "id", None), field,
    )
    return True


def next_missing_field(conversation: "Conversation") -> str | None:
    """The next intake field to ask about, or ``None`` when intake is done.

    ``FIELD_REFERRAL`` is never returned: it shares its question with
    ``FIELD_NAME``, so asking for the name asks for both.

    ``FIELD_NATIONALITY`` is never returned either: the pricing region is
    derived from the client's phone country code (``crm_client.
    detect_region_from_phone``), so asking for it is redundant. It is still
    CAPTURED opportunistically when a client volunteers it (``detect_
    nationality`` stays in :func:`capture_from_message`'s detectors), and a
    stated nationality still overrides the phone inference via
    ``support_pipeline._sync_region_from_nationality`` -- the bot simply never
    asks the question.

    ``FIELD_UNIVERSITY`` and ``FIELD_DEGREE`` are skipped when the client has
    said they are not a student (``conversation.client_not_student``): those
    questions don't apply, so the funnel goes straight to task + deadline.
    """
    not_student = bool(getattr(conversation, "client_not_student", False))
    for field in INTAKE_FIELDS:
        if field in (FIELD_REFERRAL, FIELD_NATIONALITY):
            continue
        if not_student and field in (FIELD_UNIVERSITY, FIELD_DEGREE):
            continue
        if not is_satisfied(conversation, field):
            return field
    return None


def is_complete(conversation: "Conversation") -> bool:
    """True when nothing is left to ask -- every field has a value, was
    declined, or hit its cap. This is the gate ``support_pipeline`` checks
    before it will quote a price."""
    return next_missing_field(conversation) is None


def question_for(conversation: "Conversation", field: str) -> str:
    """The question text for ``field``, and the bookkeeping that makes it
    asked-once. Marks the field pending so the next reply is attributed to
    it, and latches it into ``intake_fields_asked``."""
    conversation.pending_intake_field = field
    _mark_asked(conversation, field)
    if field == FIELD_NAME:
        # One question, two fields (script wording) -- latch both, or the
        # referral would be asked again separately straight afterwards.
        _mark_asked(conversation, FIELD_REFERRAL)
    return QUESTIONS[field]


# ══ S2 Scenario B — "Client Does Not Know Their Task" ════════════════════
# "Offer to log into their university portal securely to retrieve task
# details." The three lines below are the script's own wording, verbatim.

PORTAL_OFFER_MESSAGE = (
    "No problem. If you share your student portal credentials, I can securely "
    "log in and retrieve your task details and quote. Rest assured, your "
    "credentials are handled with the utmost confidentiality."
)

PORTAL_CREDENTIALS_ACKNOWLEDGEMENT = (
    "Thank you, I have received your credentials. Let me retrieve your due "
    "assignment details now."
)

_DOES_NOT_KNOW_TASK_RE = re.compile(
    r"\b(?:i\s+)?(?:don'?t|dont|do\s+not)\s+know\b[^.!?]{0,30}"
    r"\b(?:task|assignment|title|topic|what|which|due|name)\b"
    r"|\bnot\s+sure\b[^.!?]{0,30}\b(?:task|assignment|title|topic|due)\b"
    r"|\b(?:no|any)\s+idea\b[^.!?]{0,30}\b(?:task|assignment|title|topic|due)\b"
    r"|\bcan'?t\s+(?:remember|recall|find)\b[^.!?]{0,30}\b(?:task|assignment|title|topic|due)\b"
    r"|\bwhat(?:'s| is)\s+due\b"
    r"|\b(?:check|look\s+at|see)\s+(?:my\s+)?portal\b",
    re.IGNORECASE,
)


def looks_like_unknown_task(text: str) -> bool:
    """S2 Scenario B's trigger: the client cannot name their own task.

    Deliberately requires the uncertainty AND a task-ish noun in the same
    clause -- a bare "I don't know" answering some other question ("do you
    do referencing?") must not divert the conversation into a credentials
    request, which is the most sensitive thing this bot ever asks for.
    """
    return bool(_DOES_NOT_KNOW_TASK_RE.search(text or ""))


# Recognising that a client HAS pasted credentials, so the acknowledgement
# fires and -- critically -- so the raw text can be kept out of anywhere it
# would be stored or logged in the clear. Shape-based: a labelled
# username/password pair, or a "user / pass" style two-token line.
_CREDENTIALS_RE = re.compile(
    r"\b(?:user(?:name)?|login|id)\b\s*[:=\-]\s*\S+[\s\S]{0,60}?"
    r"\b(?:pass(?:word|wd)?|pwd)\b\s*[:=\-]\s*\S+"
    r"|\b(?:pass(?:word|wd)?|pwd)\b\s*[:=\-]\s*\S+[\s\S]{0,60}?"
    r"\b(?:user(?:name)?|login|id)\b\s*[:=\-]\s*\S+",
    re.IGNORECASE,
)


def looks_like_portal_credentials(text: str) -> bool:
    """True when the message appears to contain portal login credentials.

    Used to acknowledge them with the script's line -- and to make sure the
    raw message is never echoed back or stored in the clear (BRD §04(d):
    "never logged, never displayed").
    """
    return bool(_CREDENTIALS_RE.search(text or ""))


# The client CANNOT state their deadline ("i don't know", "not sure", "no
# deadline yet"). Checked only while the deadline question is open, so bare
# uncertainty clearly refers to the deadline -- no task noun required (unlike
# ``looks_like_unknown_task``). Drives the DBA portal-deadline flow.
_UNKNOWN_DEADLINE_RE = re.compile(
    r"\b(?:i\s+)?(?:don'?t|dont|do\s+not)\s+know\b"
    r"|\bnot\s+sure\b"
    r"|\b(?:no|any)\s+idea\b"
    r"|\bno\s+(?:fixed\s+|set\s+|exact\s+)?deadline\b"
    r"|\b(?:don'?t|dont|do\s+not)\s+have\b[^.!?]{0,25}\bdeadline\b"
    r"|\bnot\s+(?:decided|set|fixed|given|provided|assigned|confirmed)\b"
    r"|\bhaven'?t\s+(?:been\s+(?:given|told)|got|received|decided)\b"
    r"|\bdeadline\b[^.!?]{0,25}\b(?:unknown|not\s+known|not\s+decided|not\s+set|not\s+sure)\b"
    r"|\bnot\s+known\s+yet\b",
    re.IGNORECASE,
)


def looks_like_unknown_deadline(text: str) -> bool:
    """S-DBA: the client can't tell us their deadline. Only meaningful while
    the deadline question is open (the caller guards that), so a bare "i don't
    know" here is about the deadline."""
    return bool(_UNKNOWN_DEADLINE_RE.search(text or ""))


# A bare URL anywhere in the message -- the client's portal link. Not stored
# with the credentials (which are encrypted); the link itself is not a secret.
_URL_RE = re.compile(r"\bhttps?://[^\s<>\"']+", re.IGNORECASE)


def extract_url(text: str) -> str | None:
    """The first http(s) URL in the message, or ``None`` -- the portal link the
    client shares alongside their login."""
    match = _URL_RE.search(text or "")
    return match.group(0).rstrip(".,);]") if match else None


# ══ Mid-conversation corrections ═════════════════════════════════════════
# A client who RESTATES a pricing input they already gave -- "sorry, my
# degree is MBA", "actually I study at Leeds Beckett University", "change my
# university to Sussex" -- is CORRECTING it, not answering a fresh intake
# question and not describing a task. The correction must (a) overwrite the
# stored value and (b) never be mistaken for a task description. Recognition
# requires the field to be NAMED explicitly (the word "degree"/"programme" or
# "university"/"uni"/"college") together with a value the field's own detector
# accepts -- so a bare "MBA" answering the degree question is ordinary capture,
# not a correction, and the value requirement means a task sentence that merely
# contains "programme" or "college" (with no degree/university value in it)
# never trips this.
_DEGREE_FIELD_WORD_RE = re.compile(r"\b(degree|programme|program)\b", re.IGNORECASE)
_UNI_FIELD_WORD_RE = re.compile(r"\b(university|uni|college|institution|institute)\b", re.IGNORECASE)


# A QUESTION about a field is not a correction of it. Live transcript: asked
# "whats my university", the correction path ran `detect_university` over the
# question itself, extracted **"Whats My University"**, stored it, re-quoted
# against it and escalated for manual pricing -- because the extractor has no
# way to tell a value from the words around it, and the caller never checked
# whether the client was asserting or asking.
_FIELD_QUESTION_RE = re.compile(
    r"^\s*(?:so\s+|and\s+|but\s+|hey\s+|hi\s+)*"
    # `what'?s` (not `what(?:'s)?`) so the apostrophe-less "whats" matches:
    # with the optional group, "what" matched and then `\b` failed against the
    # following "s", so "whats my university" sailed past this guard.
    # `tell\s+m(?:e)?` tolerates the commonest typo -- "tell m task details"
    # went unrecognised and fell through to the generic acknowledgement.
    r"(?:what'?s|what|which|who|whose|tell\s+m(?:e)?|remind\s+m(?:e)?|"
    r"do you (?:know|remember|have)|you (?:know|remember|have))\b",
    re.IGNORECASE,
)


def asks_about_own_field(message_text: str) -> bool:
    """True when the client is ASKING what we have on file, not stating it."""
    return bool(_FIELD_QUESTION_RE.search(message_text or ""))


# A genuine, unrelated question ("what is today weather") is not how anyone
# states their university -- but `_plausible_answer_for`'s FIELD_UNIVERSITY
# branch has no positive shape to test (a university can be called anything),
# so before this it accepted such a message outright and stored it verbatim
# as the university (live: `client_university` ended up literally "what is
# today weather"). Matches `support_pipeline._looks_like_question`'s exact
# shape -- duplicated here rather than imported, since `support_pipeline`
# imports THIS module and importing back would be circular. Deliberately the
# ANCHORED form only (a WH-word opener, or a trailing "?"), not the broader
# "WH-word anywhere" variant that gate also uses for its off-topic
# acknowledgment: this is a REJECTION test feeding a plausibility gate, so it
# has to stay conservative -- "University of Leicester, not sure which campus
# though" contains "which" but is a perfectly good answer, and over-rejecting
# it would cost a real client a turn for nothing.
_QUESTION_OPENER_RE = re.compile(
    r"^\s*(?:so\s+|first\s+|actually\s+|wait\s+|also\s+|by\s+the\s+way\s*,?\s+)*"
    r"(?:what|who|when|where|why|how|which|"
    r"can\s+you|could\s+you|would\s+you|will\s+you|"
    r"do\s+you|did\s+you|does\s+it|is\s+it|are\s+you|"
    r"tell\s+me|remind\s+me|let\s+me\s+know)\b",
    re.IGNORECASE,
)


def _looks_like_question(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return False
    if stripped.endswith("?"):
        return True
    return bool(_QUESTION_OPENER_RE.match(stripped))


def detect_field_correction(message_text: str) -> tuple[str, str] | None:
    """Detect an explicit correction/restatement of the client's degree or
    university and return ``(field, value)``, or ``None``.

    Only fires when the message NAMES the field ("...degree...",
    "...university...") AND carries a value the field's detector recognises,
    so it never misfires on a task description or a bare intake answer. Degree
    is checked before university (a message can mention both words but a degree
    value -- "MBA" -- is the specific signal).

    A message that ASKS about the field is never a correction -- see
    :func:`asks_about_own_field`. Rejecting a genuine correction phrased as a
    question costs one clarifying turn; accepting a question as a correction
    overwrites a real pricing key with the words of the question."""
    text = message_text or ""
    if asks_about_own_field(text):
        return None
    if _DEGREE_FIELD_WORD_RE.search(text):
        value = detect_degree(text)
        if value:
            return FIELD_DEGREE, value
    if _UNI_FIELD_WORD_RE.search(text):
        value = detect_university(text)
        if value:
            return FIELD_UNIVERSITY, value
    return None


# ══ Sales-rep price entry (manual pricing hand-back) ═════════════════════
# When a task cannot be auto-priced the conversation is escalated for a manual
# quote. The human prices it in the portal and simply TYPES THE PRICE into the
# chat ("the price of this is AED 1650", "price: 1650", "quote 1650") before
# releasing the conversation back to the bot. This reads that number so the bot
# resumes with the human's price instead of re-running the lookup that already
# failed and escalating a second time. Role-gated at the call site
# (`support_pipeline._handle_team_entry`) -- a client typing the same words is
# ordinary chat.
# A PRICE-specific keyword must precede the number, so a rep's "deadline is
# 2026" or an order id is never read as a price. "is"/"it's" are deliberately
# NOT keywords -- "the price of this is AED 1650" still matches on "price".
_TEAM_PRICE_RE = re.compile(
    r"\b(?:price|quote|charge|cost|total|amount|priced\s+at|goes\s+for)\b[^\d]{0,25}"
    r"(?:aed|usd|gbp|eur|pkr|rs\.?|\$|£|€)?\s*"
    r"(?P<amount>\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
_TEAM_PRICE_CURRENCY_RE = re.compile(r"\b(aed|usd|gbp|eur|pkr)\b|[\$£€]", re.IGNORECASE)


def detect_team_price(text: str) -> tuple[float, str | None] | None:
    """Parse a sales-rep price message into ``(amount, currency)`` or ``None``.

    ``currency`` is the ISO/symbol the rep used, or ``None`` when they gave a
    bare number (the caller then keeps whatever currency the quote already
    carried). Requires a price keyword before the number so a stray digit
    (an order id, a word count) is not read as a price."""
    raw = (text or "").strip()
    match = _TEAM_PRICE_RE.search(raw)
    if not match:
        return None
    try:
        amount = float(match.group("amount").replace(",", ""))
    except (TypeError, ValueError):
        return None
    if amount <= 0:
        return None
    cur_match = _TEAM_PRICE_CURRENCY_RE.search(raw)
    currency = None
    if cur_match:
        currency = (cur_match.group(0) or "").upper()
        currency = {"$": "USD", "£": "GBP", "€": "EUR"}.get(currency, currency)
    return amount, currency


# ══ S2 "Manual Team Entry — Sales Rep Portal Check" ══════════════════════
# "If the client cannot or does not want to share credentials, the sales rep
# logs into the portal manually. Once the sales rep confirms the task
# details, they type a prompt into the chat:
#   Format: "Task: [Task Name] | University: [University] | Degree: [Degree]
#            | Nationality: [UAE/International]"
# Bot receives this prompt, recognises it as a team entry, pulls the correct
# price from the pricing table, and continues the sales conversation with the
# client from that point onwards -- automatically. Client experience is
# seamless -- they do not see the internal prompt, only the bot response."

TEAM_ENTRY_FIELDS = {
    "task": "task",
    "university": FIELD_UNIVERSITY,
    "degree": FIELD_DEGREE,
    "nationality": FIELD_NATIONALITY,
}

# Requires at least one "Key: value" pair separated by "|", with a recognised
# key. Deliberately strict about SHAPE (the pipe-delimited key/value form the
# script specifies) rather than about which keys are present, so a rep who
# omits a field they don't have still gets a usable entry.
_TEAM_ENTRY_PAIR_RE = re.compile(
    r"(?P<key>task|university|degree|nationality)\s*:\s*(?P<value>[^|]+)",
    re.IGNORECASE,
)


def parse_team_entry(text: str) -> dict[str, str] | None:
    """Parse a sales-rep team-entry prompt into ``{field: value}``.

    Returns ``None`` for anything that isn't one -- including an ordinary
    client sentence that happens to contain a colon. Recognition requires
    **at least two** of the four keys in the pipe-delimited form, which a
    conversational message effectively never satisfies.

    Values are returned verbatim (trimmed). Mapping them onto conversation
    fields, and the decision about *who is allowed* to send one, both belong
    to the caller -- see ``support_pipeline._handle_team_entry``.
    """
    raw = (text or "").strip()
    if not raw or "|" not in raw:
        return None
    matches = list(_TEAM_ENTRY_PAIR_RE.finditer(raw))
    if len(matches) < 2:
        return None
    entry: dict[str, str] = {}
    for match in matches:
        key = TEAM_ENTRY_FIELDS[match.group("key").lower()]
        value = " ".join(match.group("value").split()).strip(" .")
        # A rep leaving a placeholder in ("Degree: [Degree]") means "unknown",
        # not a degree literally called "[Degree]".
        if not value or (value.startswith("[") and value.endswith("]")):
            continue
        entry[key] = value[:100]
    return entry or None


def apply_team_entry(conversation: "Conversation", entry: dict[str, str]) -> list[str]:
    """Write a parsed team entry onto the conversation.

    Team entry is authoritative: unlike :func:`capture_from_message`, it
    **overwrites** existing values. A rep sends one precisely because what
    the bot inferred from chat was wrong or missing, so deferring to the
    earlier guess would defeat the point.

    Returns the fields actually changed. The task is returned under the key
    ``"task"`` for the caller to route into the quote flow; everything else
    is written straight onto its intake field.
    """
    changed: list[str] = []
    for field, value in entry.items():
        if field == "task":
            if conversation.pending_order_task != value:
                conversation.pending_order_task = value
                changed.append("task")
            continue
        attr = FIELD_ATTRS.get(field)
        if attr and getattr(conversation, attr, None) != value:
            setattr(conversation, attr, value)
            changed.append(field)
        # A value supplied by the team also closes that intake question.
        if attr:
            _mark_asked(conversation, field)
            if conversation.pending_intake_field == field:
                conversation.pending_intake_field = None
    if changed:
        logger.info(
            "sales_team_entry_applied conversation_id={} fields={}",
            getattr(conversation, "id", None), changed,
        )
    return changed


def known_facts_summary(conversation: "Conversation") -> str:
    """A compact one-line rendering of what intake has collected, for the
    LLM state block. Read-only: it reports stored values and invents
    nothing, so the model can neither re-ask for a known fact nor claim a
    fact that was never captured."""
    parts: list[str] = []
    labels = {
        FIELD_NAME: "name",
        FIELD_REFERRAL: "referred by",
        FIELD_UNIVERSITY: "university",
        FIELD_DEGREE: "degree",
        FIELD_NATIONALITY: "nationality",
    }
    for field in INTAKE_FIELDS:
        value = field_value(conversation, field)
        if value:
            parts.append(f"{labels[field]}: {value}")
    return "; ".join(parts)


# ─── Semantic fallback: "does this reply answer the question I asked?" ─────


async def classify_intake_answer(
    message_text: str,
    *,
    pending: str,
    ai_config: "AIConfig | None",
    context: str | None = None,
) -> tuple[str | None, str | None]:
    """Read a reply the deterministic detectors could not place, and say
    which intake field it actually answers.

    Returns ``(field, value)`` -- the field the client really answered and
    the value to store -- or ``(None, None)`` for "this answers nothing",
    which the caller turns into a re-ask.

    **Why this exists.** The detectors are regexes, so they recognise the
    shapes they were written for and nothing else. Tightening them (which is
    what stopped "Emirati" being stored as a degree programme) necessarily
    makes them reject some genuine answers too -- "I'm in my final year of
    the business programme" is a real answer to the degree question that no
    reasonable regex will catch. Without a semantic layer the only options
    are to accept everything (corrupting pricing keys) or reject anything
    unusual (asking a client the same question until the escalation ladder
    gives up). Both happened live.

    **The model labels; code decides.** It picks one field name from a fixed
    enum and copies a value out of the client's own words. It never chooses
    a price, a stage or a reply -- the caller stores the value under the
    field the model names and re-asks whatever is still missing, exactly as
    it would for a regex hit. A wrong label costs one misfiled soft fact; it
    cannot mint a price.

    Degrades to ``(None, None)`` on a missing/unusable AI config, a network
    failure or unparsable output -- i.e. to the ask-again ladder, which is
    the behaviour without this function at all.
    """
    if ai_config is None or not (getattr(ai_config, "api_key", "") or "").strip():
        return None, None
    if not (message_text or "").strip():
        return None, None

    from app.bot.provider import create_provider
    from app.services.prompt_safety import fence_client_text, isolation_instruction

    fenced, fence_note = fence_client_text(message_text)
    prompt = (
        "A sales assistant is collecting a client's details. The question "
        f"just asked was: \"{QUESTIONS.get(pending, pending)}\"\n\n"
        + (f"What is already known: {context}\n\n" if context else "")
        + f"{isolation_instruction()}\n{fence_note}\n{fenced}\n\n"
        "Which ONE of these does the client's message actually answer?\n"
        "  name        - the client's own name\n"
        "  referral    - how they heard about us / who referred them\n"
        "  university  - the university or college they attend\n"
        "  degree      - their degree or programme (e.g. BSc, MBA, "
        "\"final year of the business programme\")\n"
        "  nationality - their nationality or country\n"
        "  none        - it answers none of these (a question of their own, "
        "a refusal, a complaint, small talk, or a reply about the assignment "
        "rather than about themselves)\n\n"
        "Answer with JSON only: {\"field\": \"<one of the above>\", "
        "\"value\": \"<the value, copied from the client's own words>\"}\n"
        "Use \"none\" whenever you are not confident. Never invent a value "
        "the client did not give."
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You decide which question a client's reply answers. You "
                "output one label from a fixed enum and a value copied from "
                "the client's own words. You never invent information."
            ),
        },
        {"role": "user", "content": prompt},
    ]

    collected: list[str] = []
    try:
        provider = create_provider(ai_config)
        async for chunk in provider.stream_chat(
            messages=messages, tools=None, temperature=0.0, max_tokens=80
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as exc:  # pragma: no cover - real network failure path
        logger.warning("Intake answer classification failed: {}", exc)
        return None, None

    raw = "".join(collected).strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None, None
    try:
        import json

        data = json.loads(match.group(0))
    except Exception:  # noqa: BLE001
        return None, None

    field = str(data.get("field") or "").strip().lower()
    value = str(data.get("value") or "").strip()
    if field not in INTAKE_FIELDS or not value:
        return None, None
    # The model may only fill a field that is still EMPTY, and the value has
    # to survive the same plausibility test a regex hit would face. Without
    # this it could relabel a field that is already answered, or hand back
    # the very value the deterministic pass already rejected.
    if not _plausible_answer_for(value, field):
        logger.info(
            "sales_intake_llm_value_rejected field={} reason=implausible", field
        )
        return None, None
    return field, value[:80]
