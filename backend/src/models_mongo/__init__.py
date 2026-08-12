"""MongoDB Beanie Document model registry.

Auto-collected list of every Backend-owned collection's Document class,
scaffolded from UNIFIED_DATABASE_SCHEMA.md's "Backend-Owned Collections"
section. Passed to beanie.init_beanie() in src/core/mongodb.py.

Also includes the 5 jointly-owned collections (conversations, messages,
documents, knowledge_bases, document_chunks) shared with the AI Engine
module. Each carries the full merged field set from UNIFIED_DATABASE_SCHEMA.md
("Unified Collections" section) rather than a Backend-only subset — MongoDB
is schemaless, so the AI Engine module independently defining its own typed
view over the same collections is safe; there is no single-writer ownership
enforced at the database level.
"""

from .activity_log import ActivityLog
from .agent import Agent
from .agent_a2a_task import AgentA2ATask
from .agent_api_key import AgentApiKey
from .agent_api_usage import AgentApiUsage
from .agent_approval import AgentApprovalRequest
from .agent_compute import AgentCompute
from .agent_context_file import AgentContextFile
from .agent_discount_code import AgentDiscountCode
from .agent_domain import AgentDomain
from .agent_knowledge_base import AgentKnowledgeBase
from .agent_lens_alert import AgentLensAlert
from .agent_llm_config import AgentLLMConfig
from .agent_mcp_server import AgentMCPServer
from .agent_output_config import AgentOutputConfig, AgentOutputDelivery
from .agent_pricing import AgentPricing
from .agent_public_profile import AgentPublicProfile
from .agent_rating import AgentRating
from .agent_revenue import AgentRevenue
from .agent_role import AgentRole
from .agent_sub_agent import AgentSubAgent
from .agent_subscription import AgentSubscription
from .agent_template import AgentTemplate
from .agent_tool import AgentTool
from .agent_tool_call_log import AgentToolCallLog
from .agent_user import AgentUser
from .agent_user_subscription import AgentUserSubscription
from .agent_version import AgentVersion
from .agent_webhook import AgentWebhook, AgentWebhookEvent
from .agent_widget import AgentWidget, WidgetAnalytics
from .analysis_job import AnalysisJob
from .app import App
from .app_review import AppReview
from .app_store_source import AppStoreSource
from .automation_opt_out import AutomationOptOut
from .automation_sequence import AutomationSequence, AutomationStep, AutomationExecution
from .bot import Bot
from .brain_domain import BrainDomain
from .chart import Chart
from .client_module_schedule import ClientModuleSchedule
from .conversation import Conversation
from .conversation_share import ConversationShare
from .creator_profile import CreatorProfile
from .credit_balance import CreditBalance
from .credit_topup import CreditTopup
from .credit_transaction import CreditTransaction
from .crm_fallback import LocalCrmClient, LocalCrmOrder
from .custom_tool import CustomTool
from .daily_digest import DailyDigest
from .data_source import DataSource, DataSourceDocument, DataSourceSyncJob
from .database_connection import DatabaseConnection
from .dataset import Dataset
from .debate_session import DebateSession
from .diagram import Diagram
from .document import Document
from .document_chunk import DocumentChunk
from .email_template import EmailTemplate
from .erasure_request import ErasureRequest
from .escalation_event import EscalationEvent
from .followup import FollowupItem, FollowupHistory, FollowupConfig
from .ghostwriter_draft import GhostwriterDraft
from .human_contact import HumanContact
from .human_escalation import HumanEscalation
from .instalment_plan import InstalmentPlan, InstalmentSchedule
from .instalment_plan_template import InstalmentPlanTemplate
from .integration_config import IntegrationConfig
from .kb_brain import KBSyncCursor, KBEntity, KBRelationship
from .knowledge_base import KnowledgeBase
from .llm_token_usage import LLMTokenUsage
from .load_test import LoadTest
from .mcp_server import MCPServer
from .message import Message
from .monitoring_integration import MonitoringIntegration
from .negotiation_state import NegotiationState
from .oauth_app import OAuthApp
from .okta_tenant import OktaTenant
from .payment import Payment
from .permission import Permission
from .phone_call import PhoneCall
from .phone_number import PhoneNumber
from .phone_provider_credential import PhoneProviderCredential
from .platform_settings import PlatformSettings
from .pricing_item import PricingItem
from .pricing_rule import PricingRule
from .product_config import ProductConfig
from .project import Project
from .project_agent import ProjectAgent
from .proxy_config import ProxyConfig
from .question_bank_scenario import QuestionBankScenario
from .question_bank_template import QuestionBankTemplate
from .review_analytics import ReviewAnalytics
from .role import Role
from .role_permission import RolePermission
from .saml_config import SAMLConfig
from .scheduled_task import ScheduledTask, TaskExecution, TaskNotification
from .scim_token import SCIMToken
from .slack_bot import SlackBot, SlackConversation
from .social_auth_provider import SocialAuthProvider, AccountProvider
from .subscription_plan import SubscriptionPlan
from .team_invitation import TeamInvitation
from .teams_bot import TeamsBot, TeamsConversation
from .telegram_bot import TelegramBot, TelegramConversation
from .tenant import Tenant, Account, AccountRole, AccountStatus, TenantAccountJoin
from .tenant_compute_config import TenantComputeConfig
from .tenant_portal import TenantPortal
from .tenant_subscription import TenantSubscription
from .test_result import TestResult
from .test_run import TestRun
from .test_scenario import TestScenario
from .upload_file import UploadFile
from .usage_analytics import UsageAnalytics
from .user_oauth_token import UserOAuthToken
from .video_generation_job import VideoGenerationJob
from .voice_api_key import VoiceApiKey
from .voice_usage import VoiceUsage
from .whatsapp_bot import WhatsAppBot, WhatsAppConversation
from .widget_agent_route import WidgetAgentRoute
from .widget_push_subscription import WidgetPushSubscription
from .wiki_article import WikiArticle, WikiCompilationJob
from .workflow_execution import WorkflowExecution, WorkflowStepExecution
from .writing_style_profile import WritingStyleProfile

ALL_MONGO_DOCUMENTS = [
    ActivityLog,
    Agent,
    AgentA2ATask,
    AgentApiKey,
    AgentApiUsage,
    AgentApprovalRequest,
    AgentCompute,
    AgentContextFile,
    AgentDiscountCode,
    AgentDomain,
    AgentKnowledgeBase,
    AgentLensAlert,
    AgentLLMConfig,
    AgentMCPServer,
    AgentOutputConfig,
    AgentOutputDelivery,
    AgentPricing,
    AgentPublicProfile,
    AgentRating,
    AgentRevenue,
    AgentRole,
    AgentSubAgent,
    AgentSubscription,
    AgentTemplate,
    AgentTool,
    AgentToolCallLog,
    AgentUser,
    AgentUserSubscription,
    AgentVersion,
    AgentWebhook,
    AgentWebhookEvent,
    AgentWidget,
    WidgetAnalytics,
    AnalysisJob,
    App,
    AppReview,
    AppStoreSource,
    AutomationOptOut,
    AutomationSequence,
    AutomationStep,
    AutomationExecution,
    Bot,
    BrainDomain,
    Chart,
    ClientModuleSchedule,
    Conversation,
    ConversationShare,
    CreatorProfile,
    CreditBalance,
    CreditTopup,
    CreditTransaction,
    LocalCrmClient,
    LocalCrmOrder,
    CustomTool,
    DailyDigest,
    DataSource,
    DataSourceDocument,
    DataSourceSyncJob,
    DatabaseConnection,
    Dataset,
    DebateSession,
    Diagram,
    Document,
    DocumentChunk,
    EmailTemplate,
    ErasureRequest,
    EscalationEvent,
    FollowupItem,
    FollowupHistory,
    FollowupConfig,
    GhostwriterDraft,
    HumanContact,
    HumanEscalation,
    InstalmentPlan,
    InstalmentPlanTemplate,
    InstalmentSchedule,
    IntegrationConfig,
    KBSyncCursor,
    KBEntity,
    KBRelationship,
    KnowledgeBase,
    LLMTokenUsage,
    LoadTest,
    MCPServer,
    Message,
    MonitoringIntegration,
    NegotiationState,
    OAuthApp,
    OktaTenant,
    Payment,
    Permission,
    PhoneCall,
    PhoneNumber,
    PhoneProviderCredential,
    PlatformSettings,
    PricingItem,
    PricingRule,
    ProductConfig,
    Project,
    ProjectAgent,
    ProxyConfig,
    QuestionBankScenario,
    QuestionBankTemplate,
    ReviewAnalytics,
    Role,
    RolePermission,
    SAMLConfig,
    ScheduledTask,
    TaskExecution,
    TaskNotification,
    SCIMToken,
    SlackBot,
    SlackConversation,
    SocialAuthProvider,
    AccountProvider,
    SubscriptionPlan,
    TeamInvitation,
    TeamsBot,
    TeamsConversation,
    TelegramBot,
    TelegramConversation,
    Tenant,
    Account,
    TenantAccountJoin,
    TenantComputeConfig,
    TenantPortal,
    TenantSubscription,
    TestResult,
    TestRun,
    TestScenario,
    UploadFile,
    UsageAnalytics,
    UserOAuthToken,
    VideoGenerationJob,
    VoiceApiKey,
    VoiceUsage,
    WhatsAppBot,
    WhatsAppConversation,
    WidgetAgentRoute,
    WidgetPushSubscription,
    WikiArticle,
    WikiCompilationJob,
    WorkflowExecution,
    WorkflowStepExecution,
    WritingStyleProfile,
]

__all__ = ["ALL_MONGO_DOCUMENTS"] + [d.__name__ for d in ALL_MONGO_DOCUMENTS]
