# Requirements — Multimodal AI Sales & Support Platform

**Confidential — Internal Use Only**

This document lists every requirement for the two developer-built modules, independent of technology stack and independent of phase. Each requirement below applies to the module it's listed under, unless it appears in the shared section at the end.

---

## Table of Contents

1. [Bot Engine (AI) — Requirements](#1-bot-engine-ai--requirements)
2. [Backend Engine Room — Requirements](#2-backend-engine-room--requirements)
3. [Shared / Platform-Wide Requirements (Both Modules)](#3-shared--platform-wide-requirements-both-modules)

---

## 1. Bot Engine (AI) — Requirements

### 1.1 Conversation Engine
- Process incoming messages and generate responses based on persona, context, and business rules.
- Read persona settings from the database per product: agent name, role, business name, tone, response style, language, emoji enabled/disabled, AI-identity script, out-of-context redirect message.
- All persona settings must be changeable from the Admin Panel without any code change.
- Support multiple LLM providers, switchable via configuration: OpenAI, Anthropic, Google, and any provider via a provider-abstraction layer.
- Per-product LLM configuration: provider, model, temperature, max tokens; API key stored only as an environment variable, never in the database.
- Never reveal, under any circumstance, that the agent is AI or a bot. If asked directly, respond with the configured identity script (e.g. "I'm a person. I'll assist you directly.").
- Never use phrases that imply the speaker is a bot (e.g. "let me escalate," "notify my team"); use natural human-sounding alternatives instead.
- Adaptive response length: a short client message gets a short reply; a detailed message gets a detailed reply.
- Never send the same message twice in an ongoing conversation.
- Never provide free content before payment is confirmed.
- Never share writer, agent, or other client information.

### 1.2 Conversation Memory Management
- Store full conversation history per client per product, permanently — never deleted.
- Provide conversation context to the LLM intelligently rather than sending full history every time.
- Send only the most recent N messages to the LLM per request (default 20), with N configurable per product.
- Generate a summary of older context beyond the N-message window.
- Regenerate the summary periodically as the conversation grows.
- Full conversation history must always be available for Admin Panel review and export.
- Store, per conversation: conversation ID, client ID, product ID, message log (sender, content, timestamp, language), start time, last activity time, session timeout, current mode (sales/support), identified Order ID.
- Store, per message: message ID, sender (client/bot/human), message type (text/voice/file/image), original content, English-translated content, detected language, timestamp.
- Deduplicate incoming messages using a processed-message-ID store with a 24-hour time-to-live.

### 1.3 Human Mimicry
- Simulate realistic typing delays when generating responses (configurable min/max milliseconds per character).
- Show a "typing…" indicator to the client while the bot is generating a response.
- Monitor the client's own recent messaging pace (last 3–4 messages) and adapt response speed to match.
- Break long responses into smaller sequential message chunks rather than one long block (configurable max chunk size).

### 1.4 Voice Transcription
- Detect incoming voice messages from WhatsApp and the mobile App.
- Transcribe voice to text using an AI transcription model.
- Support transcription in Arabic and English.
- Pass transcribed text through the same conversation engine as typed text.
- On transcription failure, ask the client to type their message instead of failing silently.
- If voice cannot be processed after failure, escalate the conversation to a human agent.

### 1.5 File & Image Reading
- Detect uploaded files and images.
- Extract text from images using vision/OCR capability.
- Extract text from documents: PDF, Word, and plain text files.
- Pass extracted content through the conversation engine for processing.
- If the file type is unsupported, send a configurable fallback response instead of failing.

### 1.6 Language Detection
- Auto-detect the client's language: Arabic, English, or mixed.
- Respond in the same language the client is using, without ever requiring the client to select a language.
- If the client mixes Arabic and English, match the dominant language used.
- All backend data (pricing, order details, CRM entries, system records, analytics) must be stored in English regardless of the conversation's language.
- Conversation language must affect only the conversation layer, never the stored data.

### 1.7 Mode Switching (Sales ↔ Support)
- Automatically switch between Sales mode and Support mode based on conversation context.
- Evaluate mode at the start of every message — mode must never be locked for an entire conversation.
- An existing active order, or a client mentioning an Order ID, defaults the conversation to Support mode.
- Configurable support keywords per product (e.g. feedback, revision, marks, grade, delivery, file, issue, complaint, problem, submitted, resubmission, refund, cancel) trigger Support mode.
- A new client with no existing orders defaults to Sales mode.
- A client mentioning a new service, new assignment, or new enquiry switches to Sales mode — this takes priority over Support mode even if the client has existing orders.
- A client responding to proactive sales outreach is treated as Sales mode.
- If mode is ambiguous, check the CRM: an active order means Support, no active order means Sales.
- The support keyword list must be configurable per product from the Admin Panel, never hardcoded.

### 1.8 Order Identification (Support Mode)
- Before responding in Support mode, check the CRM for the client's active orders.
- If the client has exactly one active order, proceed automatically using that order.
- If the client has multiple active orders, ask the client which Order ID they mean.
- If the client does not know their Order ID, briefly list their active orders and ask which one they mean.
- Once an Order ID is confirmed, all CRM actions for the remainder of that conversation must reference that specific order.

### 1.9 Question Bank & Intent Matching
- Store a question bank per product in the database, not hardcoded.
- Provide an Admin Panel Question Bank Manager so the team can add, edit, and delete scenarios without developer involvement.
- Each question bank scenario must define: trigger description/keywords, exact bot response text, a system action type, whether an Order ID is required first, a confidence threshold override, active/inactive status, and a sort/priority order.
- Match client messages to the nearest question bank scenario using AI-based semantic intent matching — never exact keyword matching.
- Confidence threshold must be configurable per product (and overridable per scenario).
- System action types must include at minimum: read CRM data and respond; update CRM data and respond; escalate; switch to sales mode and start a new order flow; respond with configured text only.
- The bot must never guess or fabricate a response for anything not covered in the question bank.

### 1.10 Unanswered Question Handling
- If no question bank scenario matches (or confidence is below threshold), respond with a holding message (e.g. "Let me check this for you and get back to you shortly.").
- Escalate the conversation to a human agent immediately.
- Flag the CRM with a specific reason: "Unrecognised query — human review required."
- Notify the relevant team/agent with client details and the unmatched query.
- Allow the team to add the new scenario to the question bank via the Admin Panel after resolution.

### 1.11 Proactive Support Outreach
- Monitor for key order milestone events (file ready/work completed, submission confirmed, results/marks available, revised file ready).
- When an event is detected, automatically message the client on their last active channel.
- Trigger events must be configurable per product.
- Proactive message templates must be configurable per product from the Admin Panel.
- Determine and use the client's last active channel (WhatsApp or App) automatically.

### 1.12 File Sharing (Current Scope)
- The bot cannot send files directly to the client at this stage.
- When a scenario requires file sharing, tell the client their file will be shared via WhatsApp and the app shortly.
- Trigger a notification to the team to send the file manually.
- Log a CRM note: "File sharing requested — pending manual send."

### 1.13 Priority / VIP Order Marking (Current Scope)
- When a scenario requires marking an order as priority, add a CRM comment: "Marked as Priority — [reason]."
- Trigger an escalation notification to the Team Lead.

### 1.14 Revision and Feedback Handling
- When a client shares feedback, identify which Order ID it relates to.
- Acknowledge receipt of the feedback to the client.
- Log the feedback against the order in the CRM's feedback section.
- Update the order status to "Feedback" in the CRM.
- Confirm the revised delivery date to the client, pulled from the order record.
- If no revised date is set, tell the client the team will confirm shortly and trigger a team notification.

### 1.15 Unsupported Message Types
- Detect the type of every incoming message before processing (stickers, GIFs, location pins, contact cards, and any other WhatsApp message type).
- If the message type is unsupported, send a configurable fallback response per product (default: "I can only process text and file attachments. How can I assist you?").
- Log unsupported message events for analytics — never crash or go silent.

### 1.16 Session and Conversation Closure
- Support a per-product configurable session timeout (default 24 hours of inactivity).
- Within the timeout, remember the full conversation and continue naturally.
- Beyond the timeout, start a fresh session but retain the client's profile (name, contact details, past orders).
- Greet a returning client by name; never ask for information already in the CRM.

### 1.17 Multiple Orders in One Conversation
- Detect when a client mentions multiple tasks in a single conversation.
- Give each task its own negotiation flow, its own price, and its own Order ID.
- Give each order its own independent follow-up automation sequence.
- Send all confirmed Order IDs to the client together on confirmation.

### 1.18 Rate Limiting and Debounce
- Apply a debounce mechanism on all incoming message handlers, with a configurable window (default 2 seconds).
- If the same message ID is received twice, ignore the second occurrence.
- If a client sends a burst of messages within a short window (e.g. 10 messages in 5 seconds), process them as a batch and respond once.
- Make the rate-limit/debounce window configurable per product.

### 1.19 Duplicate Message Prevention
- Assign and track a unique message ID for every incoming message.
- Store processed message IDs with a 24-hour time-to-live.
- Before processing any message, check whether its ID has already been processed.
- If already processed, silently discard it — never respond twice.
- Apply deduplication consistently across all channels.

### 1.20 Session Expiry and Pricing Validity (Conversation Side)
- Treat a quoted price as valid for a configurable period (default 24 hours, matching negotiation discount validity).
- If a client returns after the validity period, generate a fresh quote using current pricing.
- If a client returns within the validity period, honour and reference the previously agreed quote.

### 1.21 Error Handling
- Never tell the client there is a technical problem unless absolutely unavoidable.
- Always attempt a silent retry before any client-facing failure message.
- Escalate automatically to a human agent if retries fail.
- Provide the human agent with full context on escalation: client name, full conversation history, and the stage reached.
- Specific handling required for: AI model unavailable (holding message, retry, escalate if unresolved after ~3 minutes); API timeout (retry with exponential backoff); invalid or unsupported message type (configurable response); voice transcription failure (ask client to type); duplicate message (silent discard, no response); rate limit exceeded (holding message, batch processing).

### 1.22 API Requirements
- Expose an endpoint to process a client message and return a bot response.
- Expose a streaming variant of the same endpoint (Server-Sent Events) for incremental response delivery.
- Expose an endpoint to retrieve full conversation history for a client.
- Expose an endpoint to retrieve a summarized conversation history for a client.
- Expose an endpoint to retrieve conversation memory state/metadata.
- Expose an endpoint to retrieve the current persona configuration for a product.
- Expose an endpoint to retrieve question bank scenarios for a product.
- Expose an endpoint to reactivate the bot after a human hand-over ("Hand Over To Bot" trigger).
- Expose a health-check endpoint.
- Every request/response must use a standard, agreed JSON structure shared across the platform.
- Every endpoint must define standard error codes with human-readable messages.
- All endpoints must be authenticated (API key header or bearer token, as defined in the shared API spec).

### 1.23 Database Requirements (Owned by This Module)
- Own and manage all tables required for conversations, messages, conversation summaries, and processed-message deduplication.
- Own and manage the question bank table.
- Every query must filter by product ID — one product must never be able to read or affect another product's data.

### 1.24 Non-Functional Requirements
- Response time (excluding LLM generation time): under 2 seconds.
- Streaming first token: under 500 milliseconds.
- LLM response latency for complex queries: under 10 seconds.
- Availability: 99.9% uptime.
- Concurrency: support at least 100 concurrent conversations.
- Error rate: under 1%.
- Database query time for conversation retrieval: under 100 milliseconds.
- Must scale 10x without requiring code changes.

### 1.25 Security Requirements
- No credentials in code — all keys, passwords, and tokens in environment variables only.
- No hardcoded values — no product names, prices, messages, or business logic in code.
- Client/product data isolation enforced on every query.
- All API communication over HTTPS only.
- All input validated; no raw user input passed into database queries.
- All internal API calls authenticated via tokens defined in the shared API spec.
- No credentials, real data, or environment files ever committed to Git.
- Use parameterized queries or an ORM to prevent SQL injection.

### 1.26 Deliverables
- Full working codebase in a private Git repository.
- A README explaining the module, setup, and configuration.
- API documentation (Postman collection or Swagger/OpenAPI).
- A deployment guide with step-by-step instructions for a clean deployment on a fresh server.
- Unit and integration test cases, included and passing.
- Database migration scripts for all owned tables.
- A documented list of all required environment variables.
- A written 14-day bug-fix commitment.

### 1.27 Testing Requirements
- Unit tests for all core functions and utilities.
- Integration tests against mock APIs.
- End-to-end tests simulating real client conversations.
- Edge-case tests: unsupported message types, rate limiting, duplicate messages, language detection.
- Performance tests: concurrent conversations, response times.
- Error-scenario tests: LLM unavailable, timeout, invalid input.

### 1.28 Acceptance Criteria
- All API endpoints implemented exactly as specified.
- All endpoints return correct data formats.
- All endpoints handle errors correctly with standard error codes.
- No hardcoded values anywhere in the codebase.
- All configurable values sourced from environment variables or the database.
- No credentials committed to Git.
- README and API documentation provided and complete.
- Test cases included and all passing.
- Clean deployment on a fresh server confirmed.
- Code reviewed and accepted by the Integration Lead.
- Module tested successfully against mock APIs.
- 14-day bug-fix commitment confirmed in writing.

---

## 2. Backend Engine Room — Requirements

### 2.1 Dynamic Pricing Engine
- Read pricing from an uploaded Excel file containing two sheets: one for UAE clients, one for International clients.
- Parse, per task row: university, degree, task name, opening price (Extra Amount 1), second offer (Extra Amount 2), third structured offer (Fixed Cost), first discount, second discount, and break-even cost.
- Select the correct sheet based on client nationality; infer nationality from phone country code if not otherwise confirmed.
- Support a semester-based pricing exception for specific universities (not per-task pricing).
- Support separate pricing for non-assignment services (e.g. supervisor meetings, presentation recording, VIVA bot, publication support, CV creation, LinkedIn profile enhancement).
- Calculate VAT (5%) and a transaction fee (4%) on the final agreed price for every order.
- Support module/bundle pricing: sum the fixed cost of every task in the bundle and start negotiation from that total rather than the standard opening price.
- Support recurring-client pricing: pull the price directly from the pricing table for the client's next due assignment, skipping the opening-quote stage; honour any university-specific exceptions to this rule.
- If a requested task is not found in the pricing table, escalate to a human agent for manual pricing rather than guessing.
- Allow the team to re-upload the pricing Excel file at any time via an API, with changes taking effect immediately.

### 2.2 Negotiation Stage Manager
- Manage a configurable, multi-stage negotiation flow (currently 13 stages).
- Advance exactly one stage per client objection — never skip a stage, and never combine a unique-selling-point argument with a price drop in the same reply.
- Enforce break-even price as an absolute floor: accept immediately at or above break-even; accept below break-even only as an absolute last resort, and never turn a client away entirely.
- Offer a 50/50 instalment plan at the appropriate stage, but never for orders flagged as urgent.
- Apply discounts with an explicit, configurable validity period (default 24 hours) and state that validity to the client when offering it.
- For recurring clients, start negotiation from the pricing-table price rather than the standard opening price (honouring any university-specific exceptions).
- Persist negotiation state per conversation: current stage, full price history offered, break-even price, last discount offered and its expiry, any client-stated budget, and an urgency flag.
- Provide the ability to read current negotiation state and to reset a negotiation.

### 2.3 Payment Processing
- Generate secure payment links through Stripe and Meezan Bank, both independently toggleable per product.
- Support a configurable preference order between payment methods.
- Confirm payment via signed webhook from the payment gateway.
- Update order/payment status upon confirmation and trigger downstream order creation.
- Retry silently if link generation fails; escalate to a human agent with full context (client details, agreed price, payment method) if retries fail.
- Verify webhook signatures before trusting any payment confirmation.
- Track payment status through defined states: link generated, link opened, payment started, payment pending, payment succeeded, payment failed.
- On payment failure, notify the conversation layer so the client can be offered an alternative payment method.

### 2.4 Instalment Plan Manager
- Support instalment rules by order type: DBA Thesis (up to 5 monthly instalments, or 4 chapter-wise instalments); MBA Dissertation (up to 3 monthly instalments); Single Assignment (50/50 split, 2 instalments maximum).
- For month-wise DBA plans: first instalment due on the date of sale, remaining instalments on the same date each following month, all instalments completed before the actual deadline (maximum 1-year spread).
- For chapter-wise DBA plans: instalments 2–4 due before each subsequent chapter begins, with dates estimated from expected chapter delivery and confirmed by the client before saving.
- For MBA monthly plans: same structure as DBA month-wise, capped at 3 instalments.
- For single-assignment plans: 50% due on date of sale, 50% due before the delivery deadline.
- Enter the full instalment schedule into the CRM automatically with exact dates — no manual entry required from the sales team.
- On a missed instalment, do not stop work; run an automated follow-up sequence before and after the due date; escalate the order to Hold only if the client does not respond after all follow-up steps.
- Provide the ability to create a plan, read a schedule, and update instalment status (pending/paid/overdue).

### 2.5 Automated Follow-Up Engine
- Send automated, time-based follow-up messages when a client goes silent at any of: mid-negotiation discussion, after receiving a quote, after agreeing to pay but before completing payment, after a payment link is sent (standard and urgent/compressed cadences), and after a missed instalment.
- Store sequences per product and per trigger event, each with configurable steps: step number, delay in hours from the previous step, a message template, a CRM action, and any additional action data.
- Stop a sequence immediately the moment the client responds, and hand the conversation back to the bot.
- Maintain separate sequences for new clients versus recurring clients.
- Update CRM lead status and add comments automatically at every sequence step, for live team visibility.
- Escalate to a senior team member if the final step in a sequence is reached with no response.
- Use defined time gaps between steps — never send messages back-to-back.
- Provide the ability to trigger a sequence and check its execution status.

### 2.6 CRM Bridge (CodeIgniter 3.1)
- Build thin API endpoints that call into the existing CI3 CRM — never touch or modify the CI3 codebase directly.
- Support client operations: find by phone number, create profile, update profile, tag to product.
- Support order operations: create order (returning an Order ID), read order status, update order status, add order comments/notes.
- Support lead operations: update lead status, add lead comments.
- Support instalment operations: create instalment plan, read instalment schedule, update instalment status.
- Support module/schedule operations: read a client category's recurring service schedule, read the next due assignment for a client.
- Support credential operations: read the username and password for a given client.
- Support order operations for the support flow additionally: read order deadline date, read grades/results if available, read feedback history, read all active orders for a client, read submission status.
- Support order write operations for the support flow: update order status (e.g. Feedback, Priority, Revision), log feedback against an order, update a revised deadline date, trigger a team notification with order details and reason.
- Use a consistent request/response JSON format across every CRM endpoint.

### 2.7 API Requirements
- Expose an endpoint to get the price for a task.
- Expose an endpoint to get a module/bundle price.
- Expose endpoints to get and advance negotiation state, and to reset a negotiation.
- Expose an endpoint to generate a payment link and one to check payment status.
- Expose endpoints to create and read an instalment plan.
- Expose endpoints to trigger an automation sequence and check its status.
- Expose endpoints to create an order in the CRM and to read/update order status.
- Expose an endpoint to get client details.
- Expose a health-check endpoint.
- Expose dedicated webhook endpoints for Stripe and Meezan Bank payment confirmations.
- Every request/response must use the same standard JSON structure agreed across the platform.
- Every endpoint must define standard error codes with human-readable messages.
- All endpoints must be authenticated as defined in the shared API spec.

### 2.8 Database Requirements (Owned by This Module)
- Own and manage the negotiation state table.
- Own and manage the payment table.
- Own and manage the instalment table.
- Own and manage the automation sequence table.
- Own and manage the automation execution/tracking table.
- Every query must filter by product ID — one product must never be able to read or affect another product's data.

### 2.9 Non-Functional Requirements
- Pricing calculation response time: under 500 milliseconds.
- Pricing accuracy: 100% — must match the source Excel file exactly.
- Webhook processing time (payment received to confirmation): under 5 seconds.
- Availability: 99.9% uptime.
- Concurrency: support at least 100 simultaneous negotiations.
- Error rate: under 1%.

### 2.10 Security Requirements
- No credentials in code — all API keys in environment variables only.
- No hardcoded values — all pricing, rules, and sequences sourced from the database.
- Client/product data isolation enforced on every query.
- All API communication over HTTPS only.
- All input validated on every endpoint.
- All internal API calls authenticated via tokens.
- No credentials, real data, or environment files ever committed to Git.
- Verify webhook signatures from Stripe and Meezan before trusting them.

### 2.11 Deliverables
- Full working codebase in a private Git repository.
- A README explaining the module, setup, and configuration.
- API documentation (Postman collection or Swagger/OpenAPI).
- A deployment guide with step-by-step instructions.
- Test cases included and passing.
- A written 14-day bug-fix commitment.

### 2.12 Testing / Milestone Demo Requirements
- Demonstrate uploading a pricing Excel file with UAE and International sheets and returning the correct price for each.
- Demonstrate at least 3 negotiation stages advancing correctly.
- Demonstrate a Stripe payment link generated and confirmed via webhook.
- Demonstrate a Meezan Bank payment link generated and confirmed via webhook.
- Demonstrate a follow-up sequence firing automatically when a client goes silent.
- Demonstrate an order created correctly in the CRM with accurate data.

### 2.13 Acceptance Criteria
- All API endpoints implemented exactly as specified.
- All endpoints return correct data formats and standard error codes.
- No hardcoded values anywhere in the codebase.
- All configurable values sourced from environment variables or the database.
- No credentials committed to Git.
- README and API documentation provided and complete.
- Test cases included and all passing.
- Clean deployment on a fresh server confirmed.
- Code reviewed and accepted by the Integration Lead.
- Module tested successfully against mock APIs.
- 14-day bug-fix commitment confirmed in writing.

---

## 3. Shared / Platform-Wide Requirements (Both Modules)

These requirements apply equally to the Bot Engine (AI) and the Backend Engine Room; each module must implement its own share of them within its own scope.

### 3.1 Configuration & Multi-Tenancy
- Every setting must be config-driven, stored in the database per product — nothing hardcoded, ever.
- Every product must be a database row, not a separate deployment; adding a new product must require only a data insert and config upload.
- No product-specific logic may live in code — all differences must come from configuration.
- One product must never be able to read or affect another product's data (enforced by product-ID filtering on every query).
- Every add-on feature must be behind a feature flag stored in the product config, toggleable instantly from the Admin Panel with no redeployment.

### 3.2 Security
- No credentials anywhere in source code — environment variables only.
- All API credentials and payment keys encrypted at rest in the database; decrypted only at the moment of use, never logged or displayed.
- All API communication over HTTPS only, no plain HTTP in production.
- All input validated on every endpoint; parameterized queries/ORM only, never raw user input in a query.
- Every internal API call authenticated via tokens defined in the shared API specification.
- No credentials, `.env` files, or real client/production data ever committed to Git.

### 3.3 Reliability & Message Handling
- Every unsupported message type must be detected and handled gracefully with a configurable response — never a crash or silence.
- Every session must have a defined, configurable timeout with graceful continuation or restart behavior.
- Multiple simultaneous orders in one conversation must each get independent handling and tracking.
- Incoming messages must be rate-limited/debounced to prevent duplicate processing from bursts or retries.
- Every order confirmation must automatically deliver the client's Order ID and app credentials.
- Duplicate messages (same message ID) must never be processed or responded to twice.
- All outbound WhatsApp business-initiated messages must comply with Meta's pre-approved template requirements.
- Refund and cancellation requests must be detected via configurable keywords and escalated immediately to a human agent, with the bot going silent.
- Conversation history must be managed for both completeness (nothing ever deleted) and efficiency (only recent context sent to the AI model, with summarization for older content).
- A standard integration test suite must be defined and passed completely, by all modules individually and then together, before any product goes live.
- Quoted prices must have a defined validity period; sessions returning after expiry must receive fresh pricing, sessions within validity must have their quote honoured.

### 3.4 Data & Backend Consistency
- Regardless of the client's conversation language, all data written to the database, CRM, and logs must be in English.
- All CRM writes and order data must be logged with adequate context; no silent failures anywhere in the system.

### 3.5 Documentation & Handoff (Both Modules)
- Every module must ship with a README, complete API documentation, a deployment guide, environment variable documentation, and a written 14-day bug-fix commitment.
- Every module must pass code review and acceptance by the Integration Lead before final payment release.
- Every module must be developed and demonstrably tested against the shared mock API server before real integration.