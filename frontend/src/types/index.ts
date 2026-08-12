// API Response Types
export interface ApiResponse<T> {
  data?: T;
  error?: string;
  message?: string;
}

// Auth Types
export interface User {
  id: string;
  email: string;
  name: string;
  role: string;
  tenant_id: string;
  created_at: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  name: string;
}

export interface AuthResponse {
  success: boolean;
  data: {
    access_token: string;
    refresh_token: string;
    expires_in: number;
    account: {
      id: string;
      email: string;
      name: string;
      status: string;
    };
    tenants?: Array<{
      tenant_id: string;
      tenant_name: string;
      role: string;
    }>;
  };
  message: string;
}

// Registration never returns session tokens — the account is INACTIVE until it's
// verified (email link) or approved by an admin, so there's nothing to log in with yet.
export interface RegisterResponse {
  success: boolean;
  data: {
    account: {
      id: string;
      email: string;
      name: string;
      status: string;
    };
    tenant: {
      id: string;
      name: string;
      plan: string;
      status: string;
    };
  };
  message: string;
}

// Structured error detail shape used by endpoints that need to distinguish *why*
// a request was rejected (e.g. account pending verification vs. wrong password)
// rather than a plain string message.
export interface ApiErrorDetail {
  code: string;
  message: string;
  account_status?: string;
}

// Pricing Types
export interface PricingRule {
  id: string;
  tenant_id: string;
  client_region: string;
  task_name: string;
  university?: string;
  degree?: string;
  opening_price: number;
  second_offer: number;
  third_offer: number;
  first_discount: number;
  second_discount: number;
  break_even_cost: number;
  is_assignment?: boolean;
  is_semester_based?: boolean;
  is_module?: boolean;
  service_category?: string;
  is_active: boolean;
  created_at: string;
}

export interface PriceBreakdown {
  subtotal: number;
  vat: number;
  vat_percentage: number;
  transaction_fee: number;
  transaction_fee_percentage: number;
  total: number;
}

export interface PriceCalculation {
  pricing_rule_id: string;
  task_name: string;
  client_region: string;
  university?: string;
  degree?: string;
  opening_price: number;
  second_offer: number;
  third_offer: number;
  first_discount: number;
  second_discount: number;
  break_even_cost: number;
  opening_total: PriceBreakdown;
  second_total: PriceBreakdown;
  third_total: PriceBreakdown;
  break_even_total: PriceBreakdown;
}

export interface BundleCalculation {
  tasks: Array<{
    task_name: string;
    third_offer: number;
    third_total: number;
  }>;
  bundle_base_price: number;
  bundle_total: number;
  task_count: number;
}

// Negotiation Types
export interface Negotiation {
  id: string;
  tenant_id: string;
  conversation_id: string;
  client_id: string;
  task_name: string;
  client_region: string;
  current_stage: number;
  current_price: number;
  initial_price: number;
  break_even_price: number;
  status: 'active' | 'closed_won' | 'closed_lost' | 'escalated';
  is_recurring_client: boolean;
  is_urgent: boolean;
  client_stated_budget?: number;
  last_discount_offered?: number;
  discount_valid_until?: string;
  created_at: string;
  updated_at: string;
}

export interface NegotiationRecommendation {
  stage: number;
  action: string;
  message_template: string;
  price_to_offer: number;
}

// Payment Types
export interface Payment {
  id: string;
  tenant_id: string;
  conversation_id: string;
  client_id: string;
  client_name: string;
  client_email: string;
  client_phone: string;
  amount: number;
  vat_amount: number;
  transaction_fee_amount: number;
  total_amount: number;
  currency: string;
  payment_provider: 'stripe' | 'meezan';
  payment_link?: string;
  external_payment_id?: string;
  status: 'pending' | 'link_generated' | 'payment_pending' | 'payment_succeeded' | 'payment_failed';
  webhook_received: boolean;
  payment_completed_at?: string;
  expires_at?: string;
  created_at: string;
}

// Instalment Types
export interface InstalmentPlan {
  id: string;
  tenant_id: string;
  conversation_id: string;
  client_id: string;
  order_id: string;
  order_type: 'dba_thesis' | 'mba_dissertation' | 'single_assignment';
  plan_type: 'monthly' | 'chapter_wise' | 'split';
  total_amount: number;
  total_instalments: number;
  instalments_paid: number;
  amount_paid: number;
  amount_pending: number;
  status: 'active' | 'completed' | 'defaulted' | 'cancelled';
  created_at: string;
}

export interface Instalment {
  id: string;
  plan_id: string;
  instalment_number: number;
  amount: number;
  due_date: string;
  paid_date?: string;
  status: 'pending' | 'paid' | 'overdue' | 'waived';
  payment_id?: string;
  description: string;
}

// Automation Types
export interface AutomationSequence {
  id: string;
  tenant_id: string;
  name: string;
  trigger_event: string;
  client_type: 'new' | 'recurring';
  is_active: boolean;
  total_steps: number;
  created_at: string;
}

export interface AutomationExecution {
  id: string;
  sequence_id: string;
  conversation_id: string;
  client_id: string;
  status: 'active' | 'paused' | 'completed' | 'stopped';
  current_step: number;
  total_steps: number;
  next_run_at?: string;
  created_at: string;
}

// CRM Types
export interface Client {
  id: string;
  tenant_id: string;
  name: string;
  email?: string;
  phone_number: string;
  university?: string;
  degree?: string;
  is_recurring: boolean;
  total_orders: number;
  total_spent: number;
  created_at: string;
}

export interface Order {
  id: string;
  tenant_id: string;
  client_id: string;
  conversation_id: string;
  task_name: string;
  university?: string;
  degree?: string;
  agreed_price: number;
  vat: number;
  transaction_fee: number;
  total_amount: number;
  payment_method: string;
  payment_status: string;
  username?: string;
  password?: string;
  portal_url?: string;
  created_at: string;
}

export interface RecentActivity {
  id: string;
  type: 'payment' | 'negotiation' | 'alert' | 'automation';
  message: string;
  amount: number | null;
  timestamp: string;
}

// Dashboard Stats
export interface DashboardStats {
  total_conversations: number;
  total_conversations_change: number;
  active_negotiations: number;
  active_negotiations_change: number;
  pending_payments: number;
  pending_payments_change: number;
  total_revenue: number;
  total_revenue_change: number;
  active_instalments: number;
  active_instalments_change: number;
  overdue_instalments: number;
  overdue_instalments_change: number;
  automation_active: number;
  automation_active_change: number;
  total_clients: number;
  total_clients_change: number;
  revenue_trend: { month: string; revenue: number }[];
  status_distribution: { name: string; value: number }[];
}

// Chat Message Types
export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: string;
  content: string;
  timestamp: string;
  metadata?: Record<string, any>;
}

export interface Conversation {
  id: string;
  agent_id: string;
  name: string;
  status: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

// Bot Agents
export interface Agent {
  id: string;
  agent_name: string;
  slug: string;
  description: string;
  agent_type: string;
  status: string;
  created_at: string;
}

// Real sales/support bot conversations — from backend's
// GET /api/v1/engine-room/conversations (the shared conversations/messages
// Mongo collection AI_module writes to), distinct from the generic-agent
// `Conversation`/`ChatMessage` types above.
export interface BotMessage {
  id: string;
  conversation_id: string;
  role: string;
  content: string;
  metadata?: Record<string, any> | null;
  attachments?: any[] | null;
  status?: string;
  created_at: string;
}

export interface BotConversation {
  id: string;
  name: string;
  status: string;
  client_id?: string | null;
  client_name?: string | null;
  client_phone?: string | null;
  order_id?: string | null;
  message_count: number;
  last_activity_at?: string | null;
  created_at: string;
  negotiation?: {
    current_stage: number;
    current_price: number;
    break_even_price: number;
    status: string;
  } | null;
  payment?: {
    payment_id: string;
    provider: string;
    status: string;
    total_amount: number;
  } | null;
  messages?: BotMessage[];
}

// Public payment transcript — from backend's no-auth
// GET /api/v1/engine-room/payments/{payment_id}/receipt, shown on the
// post-checkout /payment-success, /payment-failed, /payment-redirect pages.
export interface PaymentReceipt {
  payment_id: string;
  provider: string;
  status: string;
  amount: number;
  vat_amount: number;
  transaction_fee_amount: number;
  total_amount: number;
  currency: string;
  order_id?: string | null;
  is_instalment: boolean;
  instalment_number?: number | null;
  failure_reason?: string | null;
  created_at: string;
  completed_at?: string | null;
  payment_failed_at?: string | null;
}

// Conversations the bot escalated to a human — from backend's
// GET /api/v1/engine-room/escalation/active (reads the shared escalation_events
// collection AI_module writes to). Uses the same BotMessage shape as BotChat's
// transcript view (GET /api/v1/engine-room/conversations/{id}).
export interface EscalatedConversation {
  escalation_id: string;
  conversation_id: string;
  product_id?: string | null;
  client_id?: string | null;
  client_name?: string | null;
  client_phone?: string | null;
  reason: string;
  trigger_text?: string | null;
  escalated_at: string;
  message_count: number;
  last_message_preview?: string | null;
  last_activity_at?: string | null;
}

// Admin — Pending Account Requests
export interface PendingAccount {
  id: string;
  name: string;
  email: string;
  status: string;
  tenant_name: string | null;
  role: string | null;
  created_at: string | null;
}

// Admin — Active Accounts
export interface ActiveAccount {
  id: string;
  name: string;
  email: string;
  status: string;
  created_at: string | null;
  in_workspace: boolean;
}

// ─── AI_module admin (ARCHITECTURE.md §3.4/§8) — bots, LLM configs,
// Question Bank, and AI_module's own conversation history, all proxied
// through this backend's /api/v1/engine-room/ai-module/* routes. ───────

export interface AutoReplyRule {
  id?: string | null;
  name?: string | null;
  trigger_text?: string | null;
  keywords: string[];
  channels: string[];
  threshold?: number | null;
  reply_text?: string | null;
  enabled: boolean;
}

// A "bot" is AI_module's CustomerConfig — one row per product.
export interface Bot {
  id: string;
  name: string;
  short_code?: string | null;
  user_id: string;
  ai_config_id?: string | null;
  welcome_message?: string | null;
  offline_message?: string | null;
  domains?: string | null;
  position: string;
  enabled: boolean;
  widget_session_ttl_hours: number;
  plan: string;
  channel_category: string;

  // Persona (TRD §4.1.1)
  agent_name?: string | null;
  role?: string | null;
  business_name?: string | null;
  tone?: string | null;
  response_style?: string | null;
  ai_identity_script?: string | null;
  out_of_context_message?: string | null;
  emoji_enabled: boolean;

  // Language
  language_default: string;
  language_auto_detect: boolean;

  // Memory / session
  memory_window_n: number;
  session_timeout_hours: number;
  price_validity_hours: number;
  debounce_window_seconds: number;

  // Mode switching / Question Bank
  support_keywords?: string[] | null;
  question_bank_confidence_threshold: number;

  // Escalation
  escalation_keywords?: string[] | null;
  escalation_handover_message?: string | null;
  escalate_on_unpriceable_quote: boolean;

  // Voice / file reading
  feature_voice_enabled: boolean;
  feature_file_reading_enabled: boolean;

  // Grading
  grade_failure_threshold?: number | null;
  grade_low_threshold?: number | null;

  // Mimicry
  typing_delay_enabled?: boolean;
  typing_speed_min_ms?: number;
  typing_speed_max_ms?: number;
  response_delay_min_ms?: number;
  response_delay_max_ms?: number;
  chunk_size: number;

  created_at: string;
  updated_at: string;
}

export interface BotCreateInput extends Partial<Omit<Bot, 'id' | 'user_id' | 'created_at' | 'updated_at'>> {
  name: string;
}

export interface AiConfig {
  id: string;
  user_id: string;
  name: string;
  provider: string;
  model: string;
  api_key: string;
  api_base?: string | null;
  system_prompt?: string | null;
  temperature: number;
  max_tokens: number;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface AiConfigInput {
  name: string;
  provider: string;
  model: string;
  api_key: string;
  api_base?: string | null;
  system_prompt?: string | null;
  temperature: number;
  max_tokens: number;
  is_default: boolean;
}

export interface QuestionBankScenario {
  id: string;
  product_id: string;
  scenario_number?: number | null;
  category?: string | null;
  trigger_description: string;
  bot_response: string;
  action_type: string;
  order_id_required: boolean;
  confidence_threshold_override?: number | null;
  sort_order: number;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export const QUESTION_BANK_ACTION_TYPES = [
  'crm_read_respond',
  'crm_action_required',
  'escalate_to_team_lead',
  'trigger_sales_bot',
  'response_only',
] as const;

export interface AiMessage {
  id: string;
  conversation_id: string;
  role: string;
  content: string;
  message_type?: string | null;
  language?: string | null;
  created_at: string;
}

// AI_module's own Conversation resource — distinct from BotConversation
// (which comes from this backend's engine-room conversations collection).
export interface AiConversation {
  id: string;
  title?: string | null;
  status: string;
  client_id?: string | null;
  product_id?: string | null;
  order_id?: string | null;
  mode?: string | null;
  created_at: string;
  last_activity_at?: string | null;
  user_message_count: number;
  ai_message_count: number;
  total_message_count: number;
  first_user_message_preview?: string | null;
  messages?: AiMessage[];
}

export interface AiConversationSummary {
  conversation_id: string;
  summary?: string | null;
  covers_message_count: number;
  generated_at?: string | null;
}

export interface AiConversationMemory {
  conversation_id: string;
  memory_window_n: number;
  recent_message_count: number;
  total_message_count: number;
  has_summary: boolean;
  session_timeout_hours: number;
  session_expired: boolean;
  last_seen_at?: string | null;
}

// EngineBot — the native, tenant-scoped Bot entity: a tenant's independent
// sales bot with its own pricing, negotiation stages, question bank,
// instalments, payments, CRM clients, and automation. Named "EngineBot" (not
// "Bot") to avoid colliding with the pre-existing `Bot` type above, which is
// AI_module's CustomerConfig — persona/LLM config, linked here via
// `ai_customer_config_id`.
export type EngineBotStatus = 'draft' | 'active' | 'archived';

export interface EngineBot {
  id: string;
  tenant_id: string;
  name: string;
  status: EngineBotStatus;
  ai_customer_config_id: string | null;
  created_at: string;
  updated_at: string;
}
