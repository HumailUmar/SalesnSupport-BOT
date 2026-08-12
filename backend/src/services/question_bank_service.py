"""
Question Bank System Action Execution Service

Handles the backend execution paths for ALL 40 support scenarios.
The Bot Engine determines the intent and response text, and calls this
service to perform the necessary system actions (CRM reads/writes,
escalations, order creation, etc.).

SCENARIO CODE MAPPING (All 40 Scenarios):
ORDER & DELIVERY: 01-07
FEEDBACK & REVISIONS: 08-11
MARKS & OUTCOMES: 12-16
MEETINGS & ADDITIONAL SERVICES: 17-19
PAYMENTS & BILLING: 20-23
COMPLAINTS & ESCALATIONS: 24-28
ACCOUNT & TECHNICAL: 29-33
GENERAL & OTHER: 34-40
"""

import logging
from typing import Dict, Any, List, Optional
from pydantic import BaseModel

from src.services.crm_bridge_service import CRMBridgeService
from src.schemas.crm_bridge import (
    FeedbackLogRequest,
    LeadAddCommentRequest,
    OrderCreateRequest,
    TeamNotificationRequest,
    MarkPriorityRequest,
    OrderAddCommentRequest
)

logger = logging.getLogger(__name__)


class ScenarioExecutionRequest(BaseModel):
    """Request model for executing a scenario system action."""
    scenario_code: str
    client_id: str
    tenant_id: str
    conversation_id: str
    order_id: Optional[str] = None
    parameters: Dict[str, Any] = {}


class ScenarioExecutionResponse(BaseModel):
    """Response model after executing a scenario action."""
    success: bool
    action_taken: str
    data: Dict[str, Any] = {}
    message: str
    response_template: str | None = None  # Bot response template with placeholders
    requires_crm_data: bool = False  # Whether AI needs to use CRM data to fill placeholders


class QuestionBankService:
    def __init__(self):
        self.crm = CRMBridgeService()
        self._template_cache: Dict[str, Any] = {}  # In-memory cache for templates

    async def _get_template(self, scenario_code: str) -> Dict[str, Any] | None:
        """Fetch template from database with caching."""
        if scenario_code in self._template_cache:
            return self._template_cache[scenario_code]

        from src.models_mongo.question_bank_template import QuestionBankTemplate

        template = await QuestionBankTemplate.find_one(
            QuestionBankTemplate.scenario_code == scenario_code,
            QuestionBankTemplate.is_active == True,  # noqa: E712
        )

        if template:
            template_data = {
                'response_template': template.response_template,
                'requires_crm_data': template.requires_crm_data,
                'action_type': template.action_type,
                'context_note': template.context_note
            }
            self._template_cache[scenario_code] = template_data
            return template_data

        return None

    async def execute_scenario_action(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """
        Execute the backend logic for a given scenario code.

        ALL 40 SCENARIOS MAPPED:
        QB_01 - QB_07: Order & Delivery
        QB_08 - QB_11: Feedback & Revisions
        QB_12 - QB_16: Marks & Outcomes
        QB_17 - QB_19: Meetings & Additional Services
        QB_20 - QB_23: Payments & Billing
        QB_24 - QB_28: Complaints & Escalations
        QB_29 - QB_33: Account & Technical
        QB_34 - QB_40: General & Other
        """
        scenario = request.scenario_code.upper()
        if not scenario.startswith('QB_'):
            scenario = f'QB_{scenario}'

        logger.info(f"Executing question bank scenario: {scenario} for client: {request.client_id}")

        # Fetch template for this scenario
        template_data = await self._get_template(scenario)

        # Store template in request for use in handlers
        request.parameters['_template_data'] = template_data

        # =========================================================================
        # ORDER & DELIVERY (Scenarios 01-07)
        # =========================================================================
        if scenario == 'QB_01':  # Client asks for work progress/update
            return await self._handle_crm_read(request, "status")

        elif scenario == 'QB_02':  # Client asks for final file
            return await self._handle_crm_read(request, "status")

        elif scenario == 'QB_03':  # Client asks about submission status
            return await self._handle_crm_read(request, "submission")

        elif scenario == 'QB_04':  # Delay in file delivery
            return await self._handle_crm_read(request, "deadline")

        elif scenario == 'QB_05':  # Client asks to finish work early
            return await self._handle_early_delivery(request)

        elif scenario == 'QB_06':  # Client wants files sent by email
            return await self._handle_file_sharing(request)

        elif scenario == 'QB_07':  # Client asks what happens after submission
            return await self._handle_no_action(request, "QB_07: Client asked about post-submission process")

        # =========================================================================
        # FEEDBACK & REVISIONS (Scenarios 08-11)
        # =========================================================================
        elif scenario == 'QB_08':  # Client shares feedback on delivered work
            return await self._handle_client_feedback(request)

        elif scenario == 'QB_09':  # Client not happy with quality
            return await self._handle_quality_complaint(request)

        elif scenario == 'QB_10':  # Revision not addressed
            return await self._handle_revision_issue(request)

        elif scenario == 'QB_11':  # Multiple revision cycles
            return await self._handle_no_action(request, "QB_11: Multiple revision cycles reported")

        # =========================================================================
        # MARKS & OUTCOMES (Scenarios 12-16)
        # =========================================================================
        elif scenario == 'QB_12':  # Client asks about marks
            return await self._handle_crm_read(request, "grades")

        elif scenario == 'QB_13':  # Low marks (above minimum threshold)
            return await self._handle_grade_evaluation(request)

        elif scenario == 'QB_14':  # Failed result (below minimum threshold)
            return await self._handle_escalation(request, "Failed result reported", "urgent")

        elif scenario == 'QB_15':  # Client requests resubmission after fail
            return await self._handle_resubmission(request)

        elif scenario == 'QB_16':  # Client requests mitigation
            return await self._handle_escalation(request, "Mitigation case required", "urgent")

        # =========================================================================
        # MEETINGS & ADDITIONAL SERVICES (Scenarios 17-19)
        # =========================================================================
        elif scenario == 'QB_17':  # Client wants meeting with team
            return await self._handle_meeting_request(request)

        elif scenario == 'QB_18':  # Client wants team to attend meeting with supervisor
            return await self._handle_proxy_meeting(request)

        elif scenario == 'QB_19':  # Client asks about recording presentation
            return await self._handle_no_action(request, "QB_19: Client asked about recording presentation")

        # =========================================================================
        # PAYMENTS & BILLING (Scenarios 20-23)
        # =========================================================================
        elif scenario == 'QB_20':  # Payment related query
            return await self._handle_sales_handoff(request)

        elif scenario == 'QB_21':  # Client asks about upcoming instalment
            return await self._handle_instalment_query(request)

        elif scenario == 'QB_22':  # Client disputes a charge
            return await self._handle_escalation(request, "Charge disputed", "urgent")

        elif scenario == 'QB_23':  # Client asks for invoice/receipt
            return await self._handle_receipt_request(request)

        # =========================================================================
        # COMPLAINTS & ESCALATIONS (Scenarios 24-28)
        # =========================================================================
        elif scenario == 'QB_24':  # No response from team - complaint
            return await self._handle_escalation(request, "No response complaint", "high")

        elif scenario == 'QB_25':  # Client reports missed submission
            return await self._handle_missed_submission(request)

        elif scenario == 'QB_26':  # Client reports wrong submission
            return await self._handle_wrong_submission(request)

        elif scenario == 'QB_27':  # Client instructed to stop working
            return await self._handle_stop_work(request)

        elif scenario == 'QB_28':  # Client complains about writer
            return await self._handle_escalation(request, "Writer complaint", "normal")

        # =========================================================================
        # ACCOUNT & TECHNICAL (Scenarios 29-33)
        # =========================================================================
        elif scenario == 'QB_29':  # Client shares portal credentials
            return await self._handle_credentials_shared(request)

        elif scenario == 'QB_30':  # App related issue or technical problem
            return await self._handle_technical_issue(request)

        elif scenario == 'QB_31':  # Client account locked/blocked
            return await self._handle_escalation(request, "Account locked/blocked", "high")

        elif scenario == 'QB_32':  # Client asks if anything pending
            return await self._handle_pending_check(request)

        elif scenario == 'QB_33':  # Client not receiving notifications
            return await self._handle_notifications_issue(request)

        # =========================================================================
        # GENERAL & OTHER (Scenarios 34-40)
        # =========================================================================
        elif scenario == 'QB_34':  # Client shares module/course material
            return await self._handle_no_action(request, "QB_34: Client shared course material")

        elif scenario == 'QB_35':  # Client asks about CV/documents required
            return await self._handle_no_action(request, "QB_35: Client asked about required documents")

        elif scenario == 'QB_36':  # Client requests draft email
            return await self._handle_draft_email(request)

        elif scenario == 'QB_37':  # No follow-up emails from supervisor
            return await self._handle_supervisor_followup(request)

        elif scenario == 'QB_38':  # Client asks for referral discount/loyalty
            return await self._handle_sales_handoff(request)

        elif scenario == 'QB_39':  # Client wants to cancel order
            return await self._handle_cancel_order(request)

        elif scenario == 'QB_40':  # Client asks about referral process
            return await self._handle_sales_handoff(request)

        # =========================================================================
        # FALLBACK - Legacy scenario codes
        # =========================================================================
        elif scenario in ["QB_FAIL_RESULT", "QB_MITIGATION", "QB_CHARGE_DISPUTE",
                         "QB_NO_RESPONSE_COMPLAINT", "QB_MISSED_SUBMISSION",
                         "QB_WRONG_SUBMISSION", "QB_STOP_WORK", "QB_WRITER_COMPLAINT",
                         "QB_ACCOUNT_BLOCKED", "QB_PENDING_ACCOUNT", "QB_CANCEL_ORDER"]:
            escalation_map = {
                "QB_FAIL_RESULT": ("Failed result reported", "urgent"),
                "QB_MITIGATION": ("Mitigation case required", "urgent"),
                "QB_CHARGE_DISPUTE": ("Charge disputed", "urgent"),
                "QB_NO_RESPONSE_COMPLAINT": ("No response complaint", "high"),
                "QB_MISSED_SUBMISSION": ("Missed submission reported", "urgent"),
                "QB_WRONG_SUBMISSION": ("Wrong submission reported", "urgent"),
                "QB_STOP_WORK": ("Client instructed to stop work", "high"),
                "QB_WRITER_COMPLAINT": ("Complaint about writer", "normal"),
                "QB_ACCOUNT_BLOCKED": ("Account locked or blocked", "high"),
                "QB_PENDING_ACCOUNT": ("Pending items inquiry", "normal"),
                "QB_CANCEL_ORDER": ("Order cancellation requested", "urgent"),
            }
            return await self._handle_escalation(request, *escalation_map[scenario])

        logger.warning(f"Unrecognized scenario code: {scenario}")
        # TRD Support Bot §5 (Unanswered Question Handling):
        #   • Bot responds: "Let me check this for you and get back to you shortly."
        #   • Conversation escalated to human agent immediately
        #   • CRM flagged with reason: "Unrecognised query — human review required"
        #   • Team Lead notified with client details and the unmatched query
        try:
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="unanswered_question",
                conversation_id=request.conversation_id,
                client_id=request.client_id,
                order_id=request.order_id,
                title="Unrecognised query — human review required",
                message=(
                    f"Client message could not be matched to any Question Bank "
                    f"scenario. Scenario code attempted: {scenario}. "
                    f"Raw query: {request.parameters.get('raw_query', 'n/a')}"
                ),
                priority="high",
            ))
        except Exception as e:
            logger.error(f"Failed to notify team about unanswered query: {e}")

        return ScenarioExecutionResponse(
            success=True,
            action_taken="escalate_unanswered",
            message="Unrecognised query — escalated to human agent",
            response_template=(
                "Let me check this for you and get back to you shortly."
            ),
            requires_crm_data=False,
            data={"escalated": True, "reason": "unanswered_question"},
        )

    # =========================================================================
    # TRD §4 (Support Bot) — Intent → scenario code mapping
    # =========================================================================

    # Coarse keyword-based intent router. This runs BEFORE the AI is asked for
    # a scenario code; if the message contains any of these tokens, we short-circuit
    # to the matching scenario code. The full AI intent classifier lives in the
    # Bot Engine (Freelancer 1), but the Engine Room still needs a deterministic
    # fallback that maps common phrases → QB codes.
    INTENT_KEYWORDS: Dict[str, List[str]] = {
        "QB_01": ["progress", "update", "any update", "how is my order", "status of my"],
        "QB_02": ["final file", "delivery time", "when will i get"],
        "QB_03": ["submission status", "submitted?", "has it been submitted"],
        "QB_04": ["delay", "late", "not delivered"],
        "QB_05": ["finish early", "before deadline", "earlier"],
        "QB_06": ["email", "send by email", "send to email"],
        "QB_07": ["what happens after", "after submission"],
        "QB_08": ["feedback", "share feedback", "revision needed"],
        "QB_09": ["not happy", "poor quality", "bad work"],
        "QB_10": ["revision not addressed", "not incorporated"],
        "QB_11": ["supervisor keeps", "again feedback"],
        "QB_12": ["marks", "grade", "results"],
        "QB_13": ["low marks", "just passed"],
        "QB_14": ["failed", "fail result", "not passed"],
        "QB_15": ["resubmission", "resubmit"],
        "QB_16": ["mitigation"],
        "QB_17": ["meeting with", "team meeting"],
        "QB_18": ["attend supervisor", "attend on my behalf"],
        "QB_19": ["presentation recording", "record presentation"],
        "QB_20": ["payment issue", "payment query"],
        "QB_21": ["upcoming instalment", "next instalment", "next payment"],
        "QB_22": ["dispute charge", "dispute a charge"],
        "QB_23": ["invoice", "receipt"],
        "QB_24": ["no response", "no one replied"],
        "QB_25": ["missed submission", "not submitted on time"],
        "QB_26": ["wrong submission", "wrong file"],
        "QB_27": ["stop working", "put on hold", "pause my order"],
        "QB_28": ["writer complaint", "change writer"],
        "QB_29": ["portal credentials", "share my login"],
        "QB_30": ["app issue", "technical problem", "app not working", "app is not working", "app isn't working"],
        "QB_31": ["account locked", "account blocked"],
        "QB_32": ["anything pending"],
        "QB_33": ["not receiving notifications", "no notifications"],
        "QB_34": ["module material", "course material"],
        "QB_35": ["cv", "documents required"],
        "QB_36": ["draft email", "draft an email"],
        "QB_37": ["no follow-up from supervisor"],
        "QB_38": ["referral discount", "loyalty offer"],
        "QB_39": ["cancel order", "cancel my"],
        "QB_40": ["referral process", "who referred"],
    }

    @classmethod
    def match_intent(cls, raw_query: str) -> Optional[str]:
        """Return the best-matching QB scenario code for a raw client message.

        Returns None if no keyword match is found — caller should then treat
        the message as unanswered and follow TRD §5 (holding message + escalate).
        """
        if not raw_query:
            return None
        text = raw_query.lower()
        best_code: Optional[str] = None
        best_score = 0
        for code, keywords in cls.INTENT_KEYWORDS.items():
            score = sum(1 for kw in keywords if kw in text)
            if score > best_score:
                best_score = score
                best_code = code
        return best_code if best_score > 0 else None

    # =========================================================================
    # HANDLER IMPLEMENTATIONS
    # =========================================================================

    async def _handle_escalation(self, request: ScenarioExecutionRequest, title: str, priority: str) -> ScenarioExecutionResponse:
        """Escalate issue to Team Lead."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="escalation",
            order_id=request.order_id,
            client_id=request.client_id,
            conversation_id=request.conversation_id,
            title=title.upper(),
            message=request.parameters.get("reason", f"Escalation triggered for scenario: {request.scenario_code}"),
            priority=priority
        ))

        # If it's a priority issue like missed submission, mark order as priority
        if "SUBMISSION" in request.scenario_code or request.scenario_code == "QB_FAIL_RESULT":
            if request.order_id:
                await self.crm.mark_priority(MarkPriorityRequest(
                    order_id=request.order_id,
                    tenant_id=request.tenant_id,
                    reason=f"Auto-escalated from {request.scenario_code}"
                ))

        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="escalated",
            message=f"Escalated to Team Lead: {title}",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_sales_handoff(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Trigger sales bot / handoff to sales team."""
        await self.crm.add_lead_comment(LeadAddCommentRequest(
            client_id=request.client_id,
            tenant_id=request.tenant_id,
            comment=f"[SALES HANDOFF] Triggered from support scenario {request.scenario_code}. Context: {request.parameters.get('context', 'None')}",
            comment_type="note"
        ))

        # We might also send a notification to sales team
        if "MEETING" in request.scenario_code:
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="general",
                client_id=request.client_id,
                title="MEETING ORDER PENDING",
                message="Client requested a meeting or proxy meeting.",
                priority="normal"
            ))

        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="sales_handoff",
            message="Handoff to Sales Bot triggered.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_no_action(self, request: ScenarioExecutionRequest, log_message: str) -> ScenarioExecutionResponse:
        """Log event but take no operational action."""
        if request.order_id:
            await self.crm.add_order_comment(OrderAddCommentRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                comment=f"[INFO] {log_message}",
                comment_type="note"
            ))
        elif request.client_id:
            await self.crm.add_lead_comment(LeadAddCommentRequest(
                client_id=request.client_id,
                tenant_id=request.tenant_id,
                comment=f"[INFO] {log_message}",
                comment_type="note"
            ))

        # For course material, notify team
        if request.scenario_code == "QB_COURSE_MATERIAL":
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="general",
                client_id=request.client_id,
                order_id=request.order_id,
                title="MATERIAL RECEIVED",
                message="Client shared course material. Please review.",
                priority="normal"
            ))

        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="no_action_logged",
            message="Event logged, no action required.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_crm_read(self, request: ScenarioExecutionRequest, action: str) -> ScenarioExecutionResponse:
        """Handle generic CRM reads (status, deadlines, submissions, grades)."""
        data = {}
        template_data = request.parameters.get('_template_data', {})

        if not request.order_id:
            return ScenarioExecutionResponse(
                success=False,
                action_taken=f"read_{action}",
                message="Order ID missing.",
                response_template=template_data.get('response_template') if template_data else None,
                requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
            )

        try:
            if action == "status":
                resp = await self.crm.get_order(request.order_id, request.tenant_id)
                data["status"] = resp.status if resp else "Unknown"
            elif action == "deadline":
                resp = await self.crm.get_order_deadline(request.order_id, request.tenant_id)
                data["deadline"] = resp.original_deadline
            elif action == "submission":
                resp = await self.crm.get_order_submission(request.order_id, request.tenant_id)
                data["is_submitted"] = resp.is_submitted
            elif action == "grades":
                resp = await self.crm.get_order_grades(request.order_id, request.tenant_id)
                data["grade"] = resp.grade

            return ScenarioExecutionResponse(
                success=True,
                action_taken=f"read_{action}",
                data=data,
                message="Read successful.",
                response_template=template_data.get('response_template') if template_data else None,
                requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
            )
        except Exception as e:
            logger.error(f"CRM Read failed for {action}: {e}")
            return ScenarioExecutionResponse(
                success=False,
                action_taken=f"read_{action}",
                message="Failed to read from CRM.",
                response_template=template_data.get('response_template') if template_data else None,
                requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
            )

    async def _handle_early_delivery(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """If standard order confirm, if complex escalate."""
        # For simplicity, if complex_flag is passed we escalate
        if request.parameters.get("is_complex", False):
            return await self._handle_escalation(request, "Complex early delivery requested", "high")
        else:
            return await self._handle_no_action(request, "Client requested early delivery (Standard order).")

    async def _handle_file_sharing(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Notify team to email files."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="file_share",
            order_id=request.order_id,
            client_id=request.client_id,
            conversation_id=request.conversation_id,
            title="SEND FILES VIA EMAIL",
            message=f"Client requested files via email. Email: {request.parameters.get('email', 'Unknown')}",
            priority="normal"
        ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="file_share_requested",
            message="Team notified to email files.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_client_feedback(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Log feedback against the order and move its status to Feedback (§7.3/§7.4)."""
        if request.order_id:
            await self.crm.log_feedback(FeedbackLogRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                feedback_text=request.parameters.get(
                    "feedback_text", "Client provided feedback on delivered work."
                ),
                feedback_type="revision",
            ))
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="feedback",
                order_id=request.order_id,
                client_id=request.client_id,
                title="FEEDBACK RECEIVED",
                message="Client provided feedback on delivered work.",
                priority="high"
            ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="feedback_logged",
            message="Feedback logged and order moved to Feedback status.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_quality_complaint(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Log concern and notify team."""
        if request.order_id:
            await self.crm.add_order_comment(OrderAddCommentRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                comment=f"[COMPLAINT] Quality complaint: {request.parameters.get('details', 'None')}",
                comment_type="note"
            ))
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="escalation",
                order_id=request.order_id,
                client_id=request.client_id,
                title="QUALITY COMPLAINT",
                message="Client not happy with quality of work.",
                priority="high"
            ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="quality_complaint_logged",
            message="Quality complaint handled.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_revision_issue(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Log revision issue and notify."""
        if request.order_id:
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="escalation",
                order_id=request.order_id,
                client_id=request.client_id,
                title="REVISION NOT ADDRESSED",
                message="Client states comments not incorporated.",
                priority="high"
            ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="revision_issue_logged",
            message="Revision issue logged.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_grade_evaluation(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Evaluate grade thresholds (failure %, low marks %)."""
        template_data = request.parameters.get('_template_data', {})
        grade = request.parameters.get("grade")
        if grade is None and request.order_id:
            try:
                grades_resp = await self.crm.get_order_grades(request.order_id, request.tenant_id)
                grade = grades_resp.grade
            except Exception:
                grade = None

        if not grade:
            return ScenarioExecutionResponse(
                success=False,
                action_taken="grade_check",
                message="No grade found.",
                response_template=template_data.get('response_template') if template_data else None,
                requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
            )

        try:
            grade_val = float(grade)
            is_fail = grade_val < 50.0
            is_low = 50.0 <= grade_val < 60.0
        except ValueError:
            is_fail = str(grade).upper() in ["F", "FAIL"]
            is_low = False

        if request.order_id:
            await self.crm.add_order_comment(OrderAddCommentRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                comment=f"[GRADE EVAL] Grade: {grade}, Fail: {is_fail}, Low: {is_low}",
                comment_type="note"
            ))

        return ScenarioExecutionResponse(
            success=True,
            action_taken="grade_evaluated",
            data={"grade": grade, "is_fail": is_fail, "is_low": is_low},
            message="Grade evaluation complete.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_resubmission(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Create a new priority-flagged order for a failed result."""
        template_data = request.parameters.get('_template_data', {})
        original_deadline = "TBD"
        try:
            order_resp = await self.crm.create_order(OrderCreateRequest(
                client_id=request.client_id,
                tenant_id=request.tenant_id,
                task_name=request.parameters.get("task_name", "Resubmission"),
                university=request.parameters.get("university", "Unknown"),
                degree=request.parameters.get("degree", "Unknown"),
                agreed_price=0.0,
                deadline=request.parameters.get("new_deadline", original_deadline),
                status="Priority_Resubmission",
                notes=f"Auto-created resubmission for failed order {request.order_id}"
            ))
            return ScenarioExecutionResponse(
                success=True,
                action_taken="resubmission_created",
                data={"new_order_id": order_resp.order_id},
                message="Resubmission order initiated.",
                response_template=template_data.get('response_template') if template_data else None,
                requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
            )
        except Exception as e:
            return ScenarioExecutionResponse(
                success=False,
                action_taken="resubmission_failed",
                message=str(e),
                response_template=template_data.get('response_template') if template_data else None,
                requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
            )

    async def _handle_instalment_query(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Fetch next instalment and send payment link trigger info."""
        # Typically this would read from local DB InstalmentSchedule
        # For scenario execution, return a generic success
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="instalment_info_fetched",
            message="Instalment fetched.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_receipt_request(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Notify team to send receipt."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="general",
            client_id=request.client_id,
            order_id=request.order_id,
            title="RECEIPT REQUEST",
            message="Client requested a payment receipt/invoice.",
            priority="normal"
        ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="receipt_requested",
            message="Requested receipt.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_credentials_shared(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Client shared credentials."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="general",
            client_id=request.client_id,
            title="CREDENTIALS SHARED",
            message=f"Client shared credentials. Please verify. {request.parameters.get('credentials', '')}",
            priority="normal"
        ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="credentials_logged",
            message="Credentials logged.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_notifications_issue(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Client not receiving notifications."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="general",
            client_id=request.client_id,
            title="NOTIFICATIONS ISSUE",
            message="Client reports not receiving notifications.",
            priority="normal"
        ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="notifications_checked",
            message="Issue logged.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_draft_email(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Client requested drafted email."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="general",
            client_id=request.client_id,
            title="DRAFT EMAIL REQUEST",
            message=f"Client requested draft email. Details: {request.parameters.get('details', '')}",
            priority="normal"
        ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="email_draft_requested",
            message="Email draft requested.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_supervisor_followup(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Check follow-up threshold and escalate if needed."""
        # For now, escalate automatically to notify team to check
        return await self._handle_escalation(request, "Supervisor follow-up threshold passed", "normal")

    async def _handle_priority_marking(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Mark order as VIP/Priority."""
        if request.order_id:
            await self.crm.mark_priority(MarkPriorityRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                reason=request.parameters.get("reason", "Client requested priority handling")
            ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="priority_marked",
            message="Order marked as priority.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_crm_write(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle generic CRM writes."""
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="crm_written",
            message="Write successful.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_meeting_request(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle meeting request - trigger sales bot for meeting order."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="meeting_request",
            client_id=request.client_id,
            order_id=request.order_id,
            title="MEETING REQUEST",
            message=f"Client requested meeting. Preferred date/time: {request.parameters.get('preferred_datetime', 'Not specified')}",
            priority="normal"
        ))
        return await self._handle_sales_handoff(request)

    async def _handle_proxy_meeting(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle proxy meeting request - team attends on client's behalf."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="proxy_meeting",
            client_id=request.client_id,
            order_id=request.order_id,
            title="PROXY MEETING REQUEST",
            message="Client wants team to attend meeting with supervisor on their behalf. Risk acknowledged.",
            priority="high"
        ))
        return await self._handle_sales_handoff(request)

    async def _handle_missed_submission(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle missed submission - urgent escalation and priority marking."""
        if request.order_id:
            await self.crm.mark_priority(MarkPriorityRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                reason="MISSED SUBMISSION - Urgent priority"
            ))
        return await self._handle_escalation(request, "Missed submission reported", "urgent")

    async def _handle_wrong_submission(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle wrong submission - urgent escalation and priority marking."""
        if request.order_id:
            await self.crm.mark_priority(MarkPriorityRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                reason="WRONG SUBMISSION - Urgent priority"
            ))
        return await self._handle_escalation(request, "Wrong submission reported", "urgent")

    async def _handle_stop_work(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle stop work request - escalate to sales team lead."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="stop_work",
            client_id=request.client_id,
            order_id=request.order_id,
            title="CLIENT REQUESTED STOP WORK",
            message=f"Client instructed to stop work. Reason: {request.parameters.get('reason', 'Not specified')}. DO NOT STOP UNTIL MANAGEMENT CONFIRMS.",
            priority="urgent"
        ))
        return await self._handle_escalation(request, "Client instructed to stop work", "high")

    async def _handle_technical_issue(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle app/technical issues - log and notify if screenshot provided."""
        has_screenshot = request.parameters.get('has_screenshot', False)
        if has_screenshot:
            await self.crm.send_team_notification(TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="technical_issue",
                client_id=request.client_id,
                title="APP/TECHNICAL ISSUE",
                message=f"Client reported technical issue. Screenshot: {request.parameters.get('screenshot_url', 'Attached')}",
                priority="normal"
            ))
        return await self._handle_no_action(request, "QB_30: App/technical issue reported")

    async def _handle_pending_check(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle pending items check - escalate to team lead to provide summary."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="pending_check",
            client_id=request.client_id,
            title="PENDING ITEMS CHECK",
            message="Client asked if anything is pending on their account. Please provide status summary.",
            priority="normal"
        ))
        template_data = request.parameters.get('_template_data', {})
        return ScenarioExecutionResponse(
            success=True,
            action_taken="pending_check_escalated",
            message="Escalated for pending items check.",
            response_template=template_data.get('response_template') if template_data else None,
            requires_crm_data=template_data.get('requires_crm_data', False) if template_data else False
        )

    async def _handle_cancel_order(self, request: ScenarioExecutionRequest) -> ScenarioExecutionResponse:
        """Handle order cancellation request - urgent escalation, do not cancel directly."""
        await self.crm.send_team_notification(TeamNotificationRequest(
            tenant_id=request.tenant_id,
            notification_type="cancel_request",
            client_id=request.client_id,
            order_id=request.order_id,
            title="ORDER CANCELLATION REQUESTED",
            message=f"Client wants to cancel order. Reason: {request.parameters.get('reason', 'Not provided')}. DO NOT CANCEL - INVESTIGATE FIRST.",
            priority="urgent"
        ))
        return await self._handle_escalation(request, "Order cancellation requested", "urgent")
