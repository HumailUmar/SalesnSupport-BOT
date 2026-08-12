"""Question Bank v2 — the canonical 40 scenarios (Question_Bank_v2.pdf).

Pure data, no DB/session dependency, so it can be imported by the service,
by a future admin-seeding endpoint, or by tests without any async plumbing.
``services/question_bank_service.py::seed_default_scenarios`` is what
actually writes these rows into ``question_bank_scenarios`` for a given
product.

Each entry's ``action_type`` is one of the five Support Bot Script §4 system
action types (mirrored as string constants in ``question_bank_service.py``):
``crm_read_respond``, ``crm_action_required``, ``escalate_to_team_lead``,
``trigger_sales_bot``, ``response_only``. Classification follows the
"System Action" column of Question_Bank_v2.pdf verbatim: scenarios whose
system action only *reads* CRM data before responding are
``crm_read_respond``; scenarios that *write* (log/update status/mark
priority/create an order) are ``crm_action_required``; scenarios whose
system action explicitly triggers a chat/notification to a Team Lead (or
goes silent for a human to take over) are ``escalate_to_team_lead``;
scenarios that hand off to a new sales/order flow are ``trigger_sales_bot``;
scenarios with no CRM action at all are ``response_only``. Bot response text
is copied verbatim from the PDF, including the ``[Bracketed]`` CRM
placeholders — Phase 6/7's CRM client is what will eventually resolve those
against real order data; this phase intentionally leaves them unresolved.
"""

from __future__ import annotations

from typing import TypedDict


class QuestionBankSeedEntry(TypedDict):
    scenario_number: int
    category: str
    trigger_description: str
    bot_response: str
    action_type: str


GENERIC_STARTER_SCENARIOS: list[QuestionBankSeedEntry] = [
    # Engine Room's "AI_module Generic SaaS Refactor Brief" (2026-08-06) §H4-
    # equivalent gap: a new, non-academic tenant's only one-click Question
    # Bank seed option was this file's 40 academic scenarios above --
    # "configurable without a developer" isn't delivered by an empty form,
    # and it's actively wrong to hand a car dealership or clinic a starting
    # catalogue written for a dissertation-writing service. This is a small,
    # genuinely industry-neutral starting set covering the handful of
    # support patterns close to every business shares (status check,
    # cancellation, human handoff, payment dispute, complaint, business
    # info, new enquiry), using the SAME generic `[Order Status]`/
    # `[Order ID]`/`[Amount]`/`[Delivery Time]` placeholder tokens
    # `order_placeholders.py` already resolves against whatever order data
    # exists, regardless of what "order" means for this business. Seeded via
    # `question_bank_service.seed_generic_starter_scenarios`, a separate
    # opt-in path from `seed_default_scenarios` -- the academic 40 stay the
    # default for the existing academic tenant's own reseed button; nothing
    # about this changes their behaviour.
    {
        "scenario_number": 1,
        "category": "order_status",
        "trigger_description": (
            "Client asks for a status/progress update on something already "
            "in progress -- e.g. 'any update?', 'how is it going?', 'when "
            "will it be ready?', 'what's my order status?'."
        ),
        "bot_response": (
            "Your order is currently [Order Status]. Expected completion: "
            "[Delivery Time]. Let me know if you'd like more detail."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 2,
        "category": "cancellation_refund",
        "trigger_description": (
            "Client asks to cancel an order or requests a refund."
        ),
        "bot_response": (
            "I understand you'd like to cancel/request a refund for order "
            "[Order ID]. I'm connecting you with a team member who can "
            "process this for you."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 3,
        "category": "human_handoff",
        "trigger_description": (
            "Client explicitly asks to speak to a human, a real person, or "
            "a manager."
        ),
        "bot_response": (
            "Of course -- let me connect you with a team member who can "
            "assist you further."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 4,
        "category": "payment_issue",
        "trigger_description": (
            "Client reports a payment problem -- charged incorrectly, "
            "charged twice, payment not going through, or disputes a "
            "charge."
        ),
        "bot_response": (
            "I'm sorry for the trouble -- I'm bringing in a team member to "
            "look into this payment issue for order [Order ID] right away."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 5,
        "category": "complaint",
        "trigger_description": (
            "Client expresses dissatisfaction or frustration with the "
            "service that isn't a specific payment or order-status "
            "question -- a general complaint."
        ),
        "bot_response": (
            "I'm sorry to hear that. I'm connecting you with a team member "
            "who can address this properly."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 6,
        "category": "business_info",
        "trigger_description": (
            "Client asks a general question about the business itself -- "
            "hours, contact details, how to reach a human outside chat."
        ),
        "bot_response": (
            "I can help with that here in chat, or you're welcome to reach "
            "our team directly if you'd prefer."
        ),
        "action_type": "response_only",
    },
    {
        "scenario_number": 7,
        "category": "new_enquiry",
        "trigger_description": (
            "Client asks about pricing, availability, or starting a new "
            "order/service -- a sales enquiry rather than a question about "
            "something already ordered."
        ),
        "bot_response": (
            "Happy to help with that -- let me get you the details."
        ),
        "action_type": "trigger_sales_bot",
    },
]


QUESTION_BANK_V2_SCENARIOS: list[QuestionBankSeedEntry] = [
    # ── ORDER & DELIVERY ──
    {
        "scenario_number": 1,
        "category": "order_delivery",
        # Owns the NEUTRAL delivery question outright. Left as a bare topic
        # ("work progress / any update") it competed with scenario 4's equally
        # bare "Delay in file delivery", and the classifier sent "when will it
        # be delivered?" to the delay apology -- so a client whose order was
        # perfectly on track was told sorry for a delay that had not happened.
        "trigger_description": (
            "Client asks for a progress update or when the work will be ready "
            "— e.g. 'any update?', 'how is it going?', 'when will it be "
            "delivered?', 'when is it due?', 'is it ready yet?'. Use this "
            "whenever the client is simply asking about timing or progress and "
            "is NOT complaining that the work is late."
        ),
        "bot_response": (
            "I have checked your order and the team is currently working on it. "
            "Your final file will be ready by [Order Deadline Date]. Would you "
            "like me to share a draft version for your review?"
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 2,
        "category": "order_delivery",
        "trigger_description": "Client asks for final file",
        "bot_response": (
            "As today is the committed deadline, your final file will be shared "
            "with you by [Delivery Time]. Thank you for your patience."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 3,
        "category": "order_delivery",
        "trigger_description": "Client asks about submission status",
        "bot_response": (
            "I have checked your order. Your file has been submitted. You will "
            "receive an update on the outcome in due course."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 4,
        "category": "order_delivery",
        # Narrowed to an actual COMPLAINT. The response apologises for a delay
        # and promises a revised date, so matching it to a neutral "when will
        # it be delivered?" invents a delay and then cannot name the new date
        # (the order has no revised deadline, because nothing slipped).
        "trigger_description": (
            "Client complains that the work is LATE — the committed deadline "
            "has already passed and nothing has been delivered, e.g. 'you "
            "missed the deadline', 'this is overdue', 'it was due yesterday', "
            "'why haven't I received it?'. Do NOT use this for a neutral "
            "question about when the work will be ready — that is scenario 1."
        ),
        "bot_response": (
            "Please accept my sincere apologies for the delay. Our team "
            "identified some points for improvement during final review and "
            "has sent the file back for refinement. Your updated file will be "
            "ready by [Revised Date]."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 5,
        "category": "order_delivery",
        "trigger_description": "Client asks to finish work early",
        "bot_response": (
            "Sure, please do not worry. Your work will be completed before the "
            "actual deadline. I have noted your request."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 6,
        "category": "order_delivery",
        "trigger_description": "Client wants files sent by email",
        "bot_response": (
            "Sure. Kindly confirm your email address and we will send the "
            "files across shortly."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 7,
        "category": "order_delivery",
        "trigger_description": "Client asks what happens after all work is submitted",
        "bot_response": (
            "Your work has been submitted. You will receive an update on your "
            "results in due course. If anything further is required from your "
            "side, our team will be in touch."
        ),
        "action_type": "response_only",
    },
    # ── FEEDBACK & REVISIONS ──
    {
        "scenario_number": 8,
        "category": "feedback_revisions",
        "trigger_description": "Client shares feedback on delivered work",
        "bot_response": (
            "Thank you for providing your feedback. We appreciate your input "
            "and will address all your comments to ensure the final "
            "deliverable meets your expectations. Your revised file will be "
            "ready by [Revised Deadline Date]."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 9,
        "category": "feedback_revisions",
        "trigger_description": "Client not happy with quality of work",
        "bot_response": (
            "Please accept our apologies that the work did not meet your "
            "expectations. We take your feedback seriously and are fully "
            "committed to making the necessary improvements. Our team will "
            "review and revise the work thoroughly and keep you updated "
            "throughout the process."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 10,
        "category": "feedback_revisions",
        "trigger_description": "Revision not addressed or comments not incorporated",
        "bot_response": (
            "We appreciate your patience. We will review the feedback and "
            "ensure all comments are fully incorporated. Your revised file "
            "will be ready by [Revised Deadline Date]."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 11,
        "category": "feedback_revisions",
        "trigger_description": (
            "Client says supervisor keeps giving feedback on same work "
            "(multiple revision cycles)"
        ),
        "bot_response": (
            "Receiving ongoing feedback from your supervisor is a normal part "
            "of any iterative work process. We will continue to address each "
            "round of feedback to ensure the final output meets the required "
            "standards. Rest assured we remain committed to delivering the "
            "best possible result."
        ),
        "action_type": "response_only",
    },
    # ── MARKS & OUTCOMES ──
    {
        "scenario_number": 12,
        "category": "marks_outcomes",
        "trigger_description": "Client asks about marks",
        "bot_response": (
            "Let me check the portal for your results and I will update you "
            "within 30 minutes."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 13,
        "category": "marks_outcomes",
        "trigger_description": "Client reports low marks (above minimum threshold)",
        "bot_response": (
            "I sincerely apologise for the outcome. Let me review the "
            "feedback to understand the areas for improvement. We will work "
            "closely with you to align our efforts with the required "
            "standards and ensure better results moving forward."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 14,
        "category": "marks_outcomes",
        "trigger_description": "Client reports failed result (below minimum threshold)",
        "bot_response": (
            "Please accept my sincere apologies for this outcome. We "
            "understand how important this is and are fully committed to "
            "reviewing what went wrong. We will work with you to find the "
            "best way to address the situation and make improvements."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 15,
        "category": "marks_outcomes",
        "trigger_description": "Client requests resubmission after failed result",
        "bot_response": (
            "We would like to offer a resubmission at no additional cost, "
            "along with priority handling for your order to ensure it "
            "receives the utmost attention and care."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 16,
        "category": "marks_outcomes",
        "trigger_description": "Client requests mitigation after multiple failed attempts",
        "bot_response": (
            "As there is no further chance of resubmission, we will proceed "
            "with applying for a mitigation case on your behalf. We will make "
            "your case as strong as possible. I request your patience while "
            "this is being processed."
        ),
        "action_type": "escalate_to_team_lead",
    },
    # ── MEETINGS & ADDITIONAL SERVICES ──
    {
        "scenario_number": 17,
        "category": "meetings_services",
        "trigger_description": "Client wants a meeting with the team",
        "bot_response": (
            "Sure, we can arrange a meeting for you. Please note that this is "
            "an additional service with separate charges. Kindly confirm if "
            "you would like to proceed and share your preferred date and time."
        ),
        "action_type": "trigger_sales_bot",
    },
    {
        "scenario_number": 18,
        "category": "meetings_services",
        "trigger_description": (
            "Client wants team to attend meeting with supervisor on their behalf"
        ),
        "bot_response": (
            "Please note that attending the meeting on your behalf involves "
            "certain risks. If the supervisor identifies that a "
            "representative is attending, we will not be held responsible for "
            "any consequences. Kindly confirm if you still wish to proceed."
        ),
        "action_type": "trigger_sales_bot",
    },
    {
        "scenario_number": 19,
        "category": "meetings_services",
        "trigger_description": "Client asks about recording a presentation",
        "bot_response": (
            "Your presentation will be recorded using the appropriate "
            "platform in accordance with the relevant guidelines. Our team "
            "will confirm the recording details with you."
        ),
        "action_type": "response_only",
    },
    # ── PAYMENTS & BILLING ──
    {
        "scenario_number": 20,
        "category": "payments_billing",
        "trigger_description": "Client has a payment related query",
        "bot_response": (
            "Thank you for getting in touch. Let me connect you with the "
            "relevant team who will be able to assist you with this."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 21,
        "category": "payments_billing",
        "trigger_description": "Client asks about upcoming instalment",
        "bot_response": (
            "Your next payment of [Amount] is due on [Due Date]. You will "
            "receive a payment link shortly. Please let us know if you have "
            "any questions."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 22,
        "category": "payments_billing",
        "trigger_description": "Client disputes a charge",
        "bot_response": (
            "Thank you for raising this. Let me connect you with the "
            "relevant team who will review this with you directly."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 23,
        "category": "payments_billing",
        "trigger_description": "Client asks for invoice or receipt",
        "bot_response": (
            "Sure. Your payment receipt will be shared with you shortly. "
            "Please allow a few moments."
        ),
        "action_type": "crm_read_respond",
    },
    # ── COMPLAINTS & ESCALATIONS ──
    {
        "scenario_number": 24,
        "category": "complaints_escalations",
        "trigger_description": "No response from team — client complaining",
        "bot_response": (
            "Please accept my sincere apologies for the delay in responding. "
            "I am here to assist you. Kindly share your concern and I will "
            "make sure it is addressed immediately."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 25,
        "category": "complaints_escalations",
        "trigger_description": "Client reports missed submission",
        "bot_response": (
            "Please accept our sincere apologies for the inconvenience "
            "caused. We acknowledge this situation and are investigating it "
            "as a priority. Your order will be marked as priority and we will "
            "ensure your resubmission is delivered on time."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 26,
        "category": "complaints_escalations",
        "trigger_description": "Client reports wrong submission",
        "bot_response": (
            "Please accept our sincere apologies for this error. We are "
            "investigating the matter as a priority and are fully committed "
            "to resolving it promptly. As this was our error we will ensure "
            "it is corrected immediately."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 27,
        "category": "complaints_escalations",
        "trigger_description": "Client instructed to stop working on order",
        "bot_response": (
            "Could you please confirm the reason for putting your work on "
            "hold? Kindly share your concerns so we can assist you "
            "accordingly."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 28,
        "category": "complaints_escalations",
        "trigger_description": "Client complains about writer or wants writer changed",
        "bot_response": (
            "Thank you for sharing your feedback. We do not engage multiple "
            "team members for the same assignment as a standard practice. "
            "However, I will forward your concern to the team for review."
        ),
        "action_type": "escalate_to_team_lead",
    },
    # ── ACCOUNT & TECHNICAL ──
    {
        "scenario_number": 29,
        "category": "account_technical",
        "trigger_description": "Client shares portal or account credentials",
        "bot_response": (
            "Thank you for sharing your credentials. Let me log in and check "
            "the details for you. Please allow up to 15 minutes."
        ),
        "action_type": "crm_action_required",
    },
    {
        "scenario_number": 30,
        "category": "account_technical",
        "trigger_description": "App related issue or technical problem",
        "bot_response": (
            "Thank you for bringing this to our attention. Could you kindly "
            "share a screenshot of the issue you are experiencing? This will "
            "help us assist you more effectively."
        ),
        "action_type": "response_only",
    },
    {
        "scenario_number": 31,
        "category": "account_technical",
        "trigger_description": "Client account locked or blocked",
        "bot_response": (
            "Please allow us to check your account and we will update you "
            "shortly."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 32,
        "category": "account_technical",
        "trigger_description": "Client asks if anything is pending on their account",
        "bot_response": (
            "Sure. Please allow me a moment to check your account and I will "
            "update you shortly."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 33,
        "category": "account_technical",
        "trigger_description": "Client not receiving notifications",
        "bot_response": (
            "Thank you for letting us know. Let me check your notification "
            "settings and ensure everything is configured correctly."
        ),
        "action_type": "crm_action_required",
    },
    # ── GENERAL & OTHER ──
    {
        "scenario_number": 34,
        "category": "general_other",
        "trigger_description": "Client shares module or course material",
        "bot_response": (
            "Thank you for sharing the material. We have passed it on to the "
            "team for review and it will be incorporated into your work "
            "accordingly."
        ),
        "action_type": "response_only",
    },
    {
        "scenario_number": 35,
        "category": "general_other",
        "trigger_description": "Client asks about CV or personal documents required",
        "bot_response": (
            "Thank you. We require your documents as they are needed to "
            "complete a specific section of your work. Kindly share them at "
            "your earliest convenience."
        ),
        "action_type": "response_only",
    },
    {
        "scenario_number": 36,
        "category": "general_other",
        "trigger_description": "Client requests to draft an email on their behalf",
        "bot_response": (
            "Sure. Please share the details of your concern in full and we "
            "will draft the email for you accordingly."
        ),
        "action_type": "response_only",
    },
    {
        "scenario_number": 37,
        "category": "general_other",
        "trigger_description": "Client asks about no follow-up emails from supervisor",
        "bot_response": (
            "We review correspondence on a regular basis. As of now there is "
            "no new feedback from your supervisor. If any feedback is "
            "received our team will action it immediately and update you."
        ),
        "action_type": "crm_read_respond",
    },
    {
        "scenario_number": 38,
        "category": "general_other",
        "trigger_description": "Client asks for referral discount or loyalty offer",
        "bot_response": (
            "Thank you for your continued trust in us. Please allow me to "
            "connect you with the right person who can assist you with this."
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 39,
        "category": "general_other",
        "trigger_description": "Client wants to cancel order",
        "bot_response": (
            "We are sorry to hear that. Could you kindly share the reason for "
            "the cancellation so we can understand your concern better and "
            "see how we can help?"
        ),
        "action_type": "escalate_to_team_lead",
    },
    {
        "scenario_number": 40,
        "category": "general_other",
        "trigger_description": (
            "Client asks about referral — who referred them or referral process"
        ),
        "bot_response": (
            "Thank you for your interest. Please allow me to connect you with "
            "the right team who can assist you with this."
        ),
        "action_type": "escalate_to_team_lead",
    },
]
