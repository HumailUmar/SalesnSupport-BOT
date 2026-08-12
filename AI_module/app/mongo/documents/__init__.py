"""All Beanie document models for the AI Engine-owned MongoDB collections.

Deliberately excludes the 5 jointly-owned collections (conversations, messages,
documents, knowledge_bases, document_chunks) — see CLAUDE.md's migration notes
for why those wait for a joint decision with the Backend team.

`DOCUMENT_MODELS` is the list `app.mongo.client.init_mongo()` passes to
`beanie.init_beanie(document_models=...)`.
"""

from __future__ import annotations

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.channel import Channel
from app.mongo.documents.channel_template import ChannelTemplate
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.conversation_summary import ConversationSummary
from app.mongo.documents.customer import CustomerConfig, WebhookConfig
from app.mongo.documents.dedupe import ProcessedMessageId
from app.mongo.documents.embedding_model import EmbeddingModel
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.knowledge import Document, DocumentChunk, KnowledgeBase
from app.mongo.documents.message import Message
from app.mongo.documents.portal_order import PortalOrder
from app.mongo.documents.question_bank import QuestionBankScenario
from app.mongo.documents.retrieval_log import RetrievalLog
from app.mongo.documents.setting import Setting
from app.mongo.documents.skill import Skill
from app.mongo.documents.skill_schedule import SkillSchedule, SkillScheduleRun
from app.mongo.documents.sms_send_log import SmsSendLog
from app.mongo.documents.unsupported_message import UnsupportedMessageLog
from app.mongo.documents.user import User
from app.mongo.documents.workflow import (
    ChannelWorkflowBinding,
    SkillWorkflow,
    SkillWorkflowApproval,
    SkillWorkflowRun,
    SkillWorkflowStep,
    SkillWorkflowStepRun,
    SkillWorkflowTemplate,
)

__all__ = [
    "User",
    "AIConfig",
    "Skill",
    "EmbeddingModel",
    "CustomerConfig",
    "WebhookConfig",
    "Setting",
    "Channel",
    "ChannelTemplate",
    "PortalOrder",
    "RetrievalLog",
    "SkillSchedule",
    "SkillScheduleRun",
    "SmsSendLog",
    "ProcessedMessageId",
    "UnsupportedMessageLog",
    "ConversationSummary",
    "QuestionBankScenario",
    "EscalationEvent",
    "SkillWorkflow",
    "SkillWorkflowStep",
    "SkillWorkflowRun",
    "SkillWorkflowStepRun",
    "ChannelWorkflowBinding",
    "SkillWorkflowTemplate",
    "SkillWorkflowApproval",
    "Conversation",
    "Message",
    "KnowledgeBase",
    "Document",
    "DocumentChunk",
    "DOCUMENT_MODELS",
]

DOCUMENT_MODELS = [
    User,
    AIConfig,
    Skill,
    EmbeddingModel,
    CustomerConfig,
    WebhookConfig,
    Setting,
    Channel,
    ChannelTemplate,
    PortalOrder,
    RetrievalLog,
    SkillSchedule,
    SkillScheduleRun,
    SmsSendLog,
    ProcessedMessageId,
    UnsupportedMessageLog,
    ConversationSummary,
    QuestionBankScenario,
    EscalationEvent,
    SkillWorkflow,
    SkillWorkflowStep,
    SkillWorkflowRun,
    SkillWorkflowStepRun,
    ChannelWorkflowBinding,
    SkillWorkflowTemplate,
    SkillWorkflowApproval,
    # Jointly-owned collections (unified shape)
    Conversation,
    Message,
    KnowledgeBase,
    Document,
    DocumentChunk,
]
