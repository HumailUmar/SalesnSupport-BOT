"""Phase 5 — Question Bank Service (Support Mode).

Covers PROMPTS.md's Phase 5 Test Prompt: run all 40 Question
Bank v2 scenarios through the service using paraphrased (not verbatim)
client messages and assert every one matches its correct scenario and
action_type, then send five genuinely unmatched/off-script queries and
assert every one falls into the unanswered-question escalation flow, never
a freelanced answer.

No live LLM call is made -- ``ai_config=None`` throughout, so
``question_bank_service.match_scenario`` exercises its deterministic lexical
fallback matcher (``lexical_match``), keeping the suite offline and fast
like every other phase's tests. The 40 paraphrases below were hand-written
to reuse each scenario's distinguishing content words (not the verbatim
trigger description) while avoiding the content words of other scenarios --
i.e. real (if simple) paraphrase resolution, not a rigged stub.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.customer import CustomerConfig
from app.services import question_bank_service as qbs
from app.services.question_bank_seed_data import (
    GENERIC_STARTER_SCENARIOS,
    QUESTION_BANK_V2_SCENARIOS,
)
from tests.conftest import _make_user


LEXICAL_THRESHOLD = 0.35


async def _seed_product_with_scenarios() -> CustomerConfig:
    user = await _make_user(f"phase5-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Phase 5 Product", user_id=user.id, enabled=True)
    await product.insert()
    await qbs.seed_default_scenarios(product.id)
    return product


SCENARIOS_BY_NUMBER = {e["scenario_number"]: e for e in QUESTION_BANK_V2_SCENARIOS}


# ─── 40 paraphrased client messages, keyed by scenario number ──

PARAPHRASES: dict[int, str] = {
    1: "Hey, just checking - any update on the progress of my work?",
    2: "Is my final file ready yet?",
    3: "Could you tell me the current submission status of my order?",
    4: "Sorry to ask, but there's been a delay in the file delivery - what happened?",
    5: "Is there any way to finish the work early, ahead of the deadline?",
    6: "Sure, can you have the files sent over to my email address?",
    7: "So once everything is submitted, what happens with my work after that?",
    8: "I sent over some feedback on the work you delivered.",
    9: "Honestly I'm not too happy with the quality of the work delivered.",
    10: "My comments from last time haven't been fully addressed in this revision.",
    11: "My supervisor keeps giving new feedback on the same piece, already multiple revision cycles now.",
    12: "Can you let me know my marks please?",
    13: "My marks came back low, just above the minimum threshold I believe.",
    14: "Unfortunately I failed and my result came in below the minimum threshold.",
    15: "Since I failed, can I get a resubmission done for this result?",
    16: "I've failed this multiple times now - can we start a mitigation case for my attempts?",
    17: "We'd like to set up a meeting with your team if possible.",
    18: "Would it be possible for someone from your team to attend the supervisor meeting on my behalf?",
    19: "Just wondering, will there be a recording of my presentation session?",
    20: "I have a payment related query I was hoping to ask about.",
    21: "Could you tell me about my upcoming instalment payment?",
    22: "I have some disputes about a charge on my last payment.",
    23: "Would you be able to send me an invoice or receipt for my order?",
    24: "I haven't had any response from your team in days - I am complaining because this delay isn't acceptable.",
    25: "It looks like my submission was missed completely - what happened?",
    26: "There's been a mistake - my submission was the wrong file entirely.",
    27: "I was instructed to stop working on my order, can you tell me why?",
    28: "I'm not satisfied with the writer and I'd like the writer changed please.",
    29: "I'm going to send over my portal login and account credentials for you to check.",
    30: "The app is having a technical issue, some kind of problem I'm seeing on screen.",
    31: "My account seems to be locked, or maybe blocked somehow - I can't get in.",
    32: "Is there anything currently pending on my account that I should know about?",
    33: "I haven't been receiving any notifications lately, is something wrong with my settings?",
    34: "I'm sending over some course material and a module for your review.",
    35: "Do you need my CV or any personal documents from me for this?",
    36: "Could you help draft an email for me regarding this issue, on my behalf?",
    37: "I haven't seen any follow-up emails from my supervisor in a while, any updates?",
    38: "Do you offer any referral discount or loyalty rewards for returning clients?",
    39: "I've decided I want to cancel my order, how do we proceed?",
    40: "A friend referred me to your service - how does the referral process actually work?",
}


# ─── Five genuinely unrelated / off-script queries ─────────────

UNMATCHED_QUERIES = [
    "What's the weather like in your city today?",
    "Can you recommend a good pizza place nearby?",
    "Who won the football match last night?",
    "What's your favorite movie genre?",
    "How do I bake a chocolate cake from scratch?",
]


@pytest.fixture
async def seeded_product() -> CustomerConfig:
    return await _seed_product_with_scenarios()


# ─── Matched scenarios: all 40, paraphrased ─────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario_number", sorted(PARAPHRASES.keys()))
async def test_all_40_scenarios_match_on_paraphrased_message(
    seeded_product: CustomerConfig, scenario_number: int
):
    expected = SCENARIOS_BY_NUMBER[scenario_number]
    message = PARAPHRASES[scenario_number]

    result = await qbs.match_scenario(
        product_id=seeded_product.id,
        message_text=message,
        confidence_threshold=LEXICAL_THRESHOLD,
    )

    assert result.matched is True, (
        f"scenario {scenario_number} did not match (reason={result.reason}, "
        f"confidence={result.confidence})"
    )
    assert result.scenario_number == scenario_number
    assert result.action_type == expected["action_type"]
    assert result.bot_response == expected["bot_response"]
    assert result.escalate == (expected["action_type"] == qbs.ACTION_ESCALATE_TO_TEAM_LEAD)


# ─── Unanswered-question escalation flow ────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("message", UNMATCHED_QUERIES)
async def test_unmatched_queries_fall_into_unanswered_escalation_flow(
    seeded_product: CustomerConfig, message: str
):
    result = await qbs.match_scenario(
        product_id=seeded_product.id,
        message_text=message,
        confidence_threshold=LEXICAL_THRESHOLD,
    )

    assert result.matched is False
    assert result.action_type is None
    assert result.scenario_number is None
    assert result.bot_response == qbs.UNANSWERED_HOLDING_MESSAGE
    assert result.escalate is True


def test_unanswered_constants_match_support_bot_script_section_5():
    # Verbatim strings from Support Bot Script §5 -- pinned so a future
    # refactor can't accidentally reword the escalation contract.
    assert qbs.UNANSWERED_HOLDING_MESSAGE == (
        "Let me check this for you and get back to you shortly."
    )
    assert qbs.UNANSWERED_CRM_FLAG_REASON == (
        "Unrecognised query — human review required"
    )


# ─── Never freelance: bot_response always comes from config, verbatim ──


@pytest.mark.asyncio
async def test_matched_bot_response_is_always_the_configured_text_verbatim(
    seeded_product: CustomerConfig,
):
    async def _always_scenario_12(_text, _scenarios):
        return 12, 0.99

    result = await qbs.match_scenario(
        product_id=seeded_product.id,
        message_text="anything at all, the match_fn ignores this",
        confidence_threshold=LEXICAL_THRESHOLD,
        match_fn=_always_scenario_12,
    )

    assert result.bot_response == SCENARIOS_BY_NUMBER[12]["bot_response"]


# ─── Confidence threshold gating ─────────────────────────────────


@pytest.mark.asyncio
async def test_below_threshold_match_still_escalates(seeded_product: CustomerConfig):
    async def _weak_match(_text, _scenarios):
        return 12, 0.1  # a real scenario, but low confidence

    result = await qbs.match_scenario(
        product_id=seeded_product.id,
        message_text="marks",
        confidence_threshold=LEXICAL_THRESHOLD,
        match_fn=_weak_match,
    )

    assert result.matched is False
    assert result.reason == "below_confidence_threshold"
    assert result.bot_response == qbs.UNANSWERED_HOLDING_MESSAGE


@pytest.mark.asyncio
async def test_per_scenario_confidence_override_takes_precedence(
    seeded_product: CustomerConfig,
):
    async def _match_scenario_12_at_0_6(_text, _scenarios):
        return 12, 0.6

    # Product-level threshold (0.35) would pass 0.6, but a strict
    # per-scenario override (0.8) must still force escalation.
    scenarios = await qbs.load_scenarios(seeded_product.id)
    scenario_12 = next(s for s in scenarios if s.scenario_number == 12)
    scenario_12.confidence_threshold_override = 0.8
    await scenario_12.save()

    result = await qbs.match_scenario(
        product_id=seeded_product.id,
        message_text="marks",
        confidence_threshold=LEXICAL_THRESHOLD,
        match_fn=_match_scenario_12_at_0_6,
    )

    assert result.matched is False
    assert result.reason == "below_confidence_threshold"


# ─── Seeding behaviour ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_seed_default_scenarios_loads_all_40_and_is_idempotent():
    user = await _make_user(f"phase5-seed-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Seed Product", user_id=user.id, enabled=True)
    await product.insert()
    first = await qbs.seed_default_scenarios(product.id)
    product_id = product.id

    assert len(first) == 40
    assert {s.scenario_number for s in first} == set(range(1, 41))

    second = await qbs.seed_default_scenarios(product_id)

    assert len(second) == 40  # no duplicates on a second call


async def test_seed_generic_starter_scenarios_is_industry_neutral_and_idempotent():
    """The alternative starting catalogue for a non-academic tenant (2026-08-06
    gap: the only prior one-click seed option was the 40 academic scenarios)."""
    user = await _make_user(f"phase5-generic-seed-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Generic Seed Product", user_id=user.id, enabled=True)
    await product.insert()

    first = await qbs.seed_generic_starter_scenarios(product.id)
    assert len(first) == len(GENERIC_STARTER_SCENARIOS)
    assert len(first) > 0

    # No academic vocabulary anywhere in the seeded content.
    academic_terms = ("university", "degree", "dissertation", "thesis", "assignment", "writer", "grade", "marks")
    blob = " ".join(f"{s.trigger_description} {s.bot_response} {s.category}" for s in first).lower()
    for term in academic_terms:
        assert term not in blob, f"generic starter scenario unexpectedly contains {term!r}"

    second = await qbs.seed_generic_starter_scenarios(product.id)
    assert len(second) == len(first)  # idempotent, no duplicates


async def test_seed_generic_starter_scenarios_does_not_touch_an_already_seeded_product():
    """A product already seeded with the academic 40 (or anything else) must
    not be silently topped up with the generic set too -- same no-op-unless-
    empty contract as seed_default_scenarios."""
    user = await _make_user(f"phase5-generic-seed-noop-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Already Seeded Product", user_id=user.id, enabled=True)
    await product.insert()

    await qbs.seed_default_scenarios(product.id)
    result = await qbs.seed_generic_starter_scenarios(product.id)

    assert len(result) == 40  # returned the EXISTING academic rows, added nothing


@pytest.mark.asyncio
async def test_no_scenarios_configured_falls_back_to_unanswered():
    user = await _make_user(f"phase5-empty-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Empty Product", user_id=user.id, enabled=True)
    await product.insert()

    result = await qbs.match_scenario(
        product_id=product.id, message_text="anything at all"
    )

    assert result.matched is False
    assert result.reason == "no_scenarios_configured"


# ─── Multi-product isolation ──────────────────────────────────────


@pytest.mark.asyncio
async def test_scenarios_are_isolated_per_product():
    user_a = await _make_user(f"phase5-a-{uuid.uuid4().hex[:8]}")
    user_b = await _make_user(f"phase5-b-{uuid.uuid4().hex[:8]}")
    product_a = CustomerConfig(name="Product A", user_id=user_a.id, enabled=True)
    product_b = CustomerConfig(name="Product B", user_id=user_b.id, enabled=True)
    await product_a.insert()
    await product_b.insert()
    await qbs.seed_default_scenarios(product_a.id)

    result = await qbs.match_scenario(
        product_id=product_b.id,
        message_text=PARAPHRASES[12],
        confidence_threshold=LEXICAL_THRESHOLD,
    )

    # Product B has no scenarios of its own -- must never match Product A's.
    assert result.matched is False
    assert result.reason == "no_scenarios_configured"


# ─── Action type coverage sanity check ────────────────────────────


def test_seed_data_covers_all_five_canonical_action_types():
    action_types = {e["action_type"] for e in QUESTION_BANK_V2_SCENARIOS}
    assert action_types == qbs.VALID_ACTION_TYPES
    assert len(QUESTION_BANK_V2_SCENARIOS) == 40
    assert {e["scenario_number"] for e in QUESTION_BANK_V2_SCENARIOS} == set(range(1, 41))


# ─── Pure lexical_match unit coverage ──────────────────────────────


def test_lexical_match_empty_message_returns_no_match():
    from app.mongo.documents.question_bank import QuestionBankScenario

    scenario = QuestionBankScenario(
        product_id="p1",
        scenario_number=1,
        trigger_description="Client asks for work progress",
        bot_response="...",
        action_type=qbs.ACTION_RESPONSE_ONLY,
    )
    number, confidence = qbs.lexical_match("   ", [scenario])
    assert number is None
    assert confidence == 0.0


def test_lexical_match_short_trigger_does_not_dominate_longer_specific_one():
    from app.mongo.documents.question_bank import QuestionBankScenario

    generic = QuestionBankScenario(
        product_id="p1",
        scenario_number=12,
        trigger_description="Client asks about marks",
        bot_response="...",
        action_type=qbs.ACTION_CRM_READ_RESPOND,
    )
    specific = QuestionBankScenario(
        product_id="p1",
        scenario_number=14,
        trigger_description="Client reports failed result (below minimum threshold)",
        bot_response="...",
        action_type=qbs.ACTION_ESCALATE_TO_TEAM_LEAD,
    )
    number, confidence = qbs.lexical_match(
        "Unfortunately I failed and my result came in below the minimum threshold marks-wise",
        [generic, specific],
    )
    assert number == 14
