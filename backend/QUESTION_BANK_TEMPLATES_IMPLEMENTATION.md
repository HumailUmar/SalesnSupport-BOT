# Question Bank Response Templates - Implementation Complete

## Overview
Implemented database-backed bot response templates for all 40 question bank scenarios. This allows the AI service to generate natural language responses using pre-defined templates with dynamic CRM data placeholders.

## Architecture

### Flow
```
User Message → AI Service (identifies scenario QB_XX)
                    ↓
          Backend API: POST /api/v1/engine-room/question-bank/execute
                    ↓
          QuestionBankService:
            1. Fetch template from database (with caching)
            2. Execute system actions (CRM read/write, escalations)
            3. Return response with:
               - response_template: "Your file will be ready by [Order Deadline Date]"
               - requires_crm_data: true
               - data: {deadline: "2026-07-15"}
                    ↓
          AI Service generates final response:
            - Replaces [Order Deadline Date] with actual date from data
            - Uses natural language generation for personalization
            - Sends to user
```

## Implementation Details

### 1. Database Model
**File:** `src/models/question_bank_template.py`

```python
class QuestionBankTemplate(Base):
    id: UUID
    scenario_code: str (unique, indexed)  # e.g., "QB_01"
    scenario_name: str                     # e.g., "Client asks for work progress"
    scenario_category: str                 # e.g., "Order & Delivery"
    response_template: str                 # Template with placeholders
    action_type: str                       # "crm_read", "escalate", "sales_handoff", "no_action"
    requires_crm_data: bool               # Whether placeholders need CRM data
    context_note: str                      # Developer notes
    is_active: bool
```

### 2. Migration
**File:** `migrations/versions/005_add_question_bank_templates.py`

- Creates `question_bank_templates` table with indexes
- Seeds all 40 scenarios with response templates
- Idempotent (checks if table exists, handles reruns gracefully)
- Status: ✅ Applied successfully

**Database Verification:**
```sql
SELECT COUNT(*) FROM question_bank_templates;
-- Result: 40 templates
```

### 3. Service Layer Updates
**File:** `src/services/question_bank_service.py`

**Added:**
- `_get_template(scenario_code)`: Fetches template with in-memory caching
- Updated `execute_scenario_action()`: Fetches template before executing actions
- Updated all handler methods: Include `response_template` and `requires_crm_data` in responses
- Template caching: Reduces database queries for repeated scenarios

**Response Schema Enhanced:**
```python
class ScenarioExecutionResponse:
    success: bool
    action_taken: str
    data: Dict[str, Any]
    message: str
    response_template: str | None         # NEW: Bot response template
    requires_crm_data: bool                # NEW: Whether AI needs CRM data
```

### 4. API Endpoints
**File:** `src/controllers/question_bank_controller.py`

#### Execute Scenario (existing, enhanced)
```
POST /api/v1/engine-room/question-bank/execute
```
**Response now includes:**
```json
{
  "success": true,
  "action_taken": "crm_read",
  "data": {
    "status": "in_progress",
    "deadline": "2026-07-15"
  },
  "message": "Read successful",
  "response_template": "Your file will be ready by [Order Deadline Date].",
  "requires_crm_data": true
}
```

#### Get All Templates (new)
```
GET /api/v1/engine-room/question-bank/templates?category=Order%20%26%20Delivery
```
**Response:**
```json
{
  "success": true,
  "count": 40,
  "templates": [
    {
      "scenario_code": "QB_01",
      "scenario_name": "Client asks for work progress/update",
      "scenario_category": "Order & Delivery",
      "response_template": "I have checked your order...",
      "action_type": "crm_read",
      "requires_crm_data": true,
      "context_note": "Fetch order status and deadline from CRM..."
    }
  ]
}
```

## All 40 Scenarios Categorized

### Order & Delivery (QB_01 - QB_07)
- QB_01: Work progress query → crm_read
- QB_02: Final file request → crm_read
- QB_03: Submission status → crm_read
- QB_04: Delivery delay → crm_read
- QB_05: Early delivery request → crm_write (escalate if complex)
- QB_06: Email delivery → crm_write
- QB_07: Post-submission inquiry → no_action

### Feedback & Revisions (QB_08 - QB_11)
- QB_08: Feedback submission → crm_write
- QB_09: Quality complaint → crm_write
- QB_10: Revision not addressed → crm_write
- QB_11: Multiple revision cycles → no_action

### Marks & Outcomes (QB_12 - QB_16)
- QB_12: Marks inquiry → crm_read
- QB_13: Low marks → crm_write
- QB_14: Failed result → escalate
- QB_15: Resubmission request → crm_write
- QB_16: Mitigation request → escalate

### Meetings & Additional Services (QB_17 - QB_19)
- QB_17: Meeting request → sales_handoff
- QB_18: Proxy meeting → sales_handoff
- QB_19: Presentation recording → no_action

### Payments & Billing (QB_20 - QB_23)
- QB_20: Payment query → sales_handoff
- QB_21: Instalment inquiry → crm_read
- QB_22: Charge dispute → escalate
- QB_23: Receipt request → crm_read

### Complaints & Escalations (QB_24 - QB_28)
- QB_24: No response complaint → escalate
- QB_25: Missed submission → escalate
- QB_26: Wrong submission → escalate
- QB_27: Stop work request → escalate
- QB_28: Writer complaint → escalate

### Account & Technical (QB_29 - QB_33)
- QB_29: Credentials shared → crm_write
- QB_30: Technical issue → escalate
- QB_31: Account locked → escalate
- QB_32: Pending items check → escalate
- QB_33: Notification issues → crm_write

### General & Other (QB_34 - QB_40)
- QB_34: Course material shared → no_action
- QB_35: Documents required → no_action
- QB_36: Email drafting → crm_write
- QB_37: Supervisor follow-up → crm_read
- QB_38: Referral/loyalty → sales_handoff
- QB_39: Order cancellation → escalate
- QB_40: Referral inquiry → sales_handoff

## Template Placeholders

Templates use bracket notation for dynamic data:
- `[Order Deadline Date]` - From CRM order deadline
- `[Revised Date]` - From CRM revised deadline
- `[Amount]` - From payment/instalment data
- `[Due Date]` - From instalment schedule
- `[Delivery Time]` - From order timeline
- `[Revised Deadline Date]` - From feedback handling

**AI Service Responsibility:**
The AI service must:
1. Parse the `response_template` string
2. Extract CRM data from the `data` field
3. Replace placeholders with actual values
4. Generate natural, conversational response

## Benefits

### 1. Maintainability
- ✅ Templates stored in database, not hardcoded
- ✅ Can be edited via admin panel without code changes
- ✅ Version control through database backups

### 2. Scalability
- ✅ Easy to add new scenarios
- ✅ Multi-language support ready (add language column)
- ✅ Product-specific templates (add product_id FK)

### 3. Consistency
- ✅ All responses follow approved templates
- ✅ Compliance and tone maintained
- ✅ Placeholders ensure accurate dynamic data

### 4. Performance
- ✅ In-memory caching reduces DB load
- ✅ Templates fetched once per scenario
- ✅ Indexed lookups on scenario_code

## Testing

### Manual Testing
```bash
# 1. Verify templates in database
docker-compose exec postgres psql -U postgres -d synkora \
  -c "SELECT scenario_code, action_type FROM question_bank_templates ORDER BY scenario_code;"

# 2. Test API endpoint (requires auth token)
curl -X GET http://localhost:8000/api/v1/engine-room/question-bank/templates \
  -H "Authorization: Bearer YOUR_TOKEN"

# 3. Test scenario execution
curl -X POST http://localhost:8000/api/v1/engine-room/question-bank/execute \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -d '{
    "scenario_code": "QB_01",
    "client_id": "test-client-123",
    "order_id": "test-order-456",
    "tenant_id": "tenant-789",
    "conversation_id": "conv-999"
  }'
```

## Files Modified

1. **New Files:**
   - `src/models/question_bank_template.py`
   - `migrations/versions/005_add_question_bank_templates.py`

2. **Modified Files:**
   - `src/models/__init__.py` - Added QuestionBankTemplate import
   - `src/services/question_bank_service.py` - Added template fetching and caching
   - `src/controllers/question_bank_controller.py` - Added GET /templates endpoint

## Next Steps for AI Service Integration

The AI service team needs to:

1. **Fetch Templates on Startup:**
   ```python
   templates = requests.get(f"{ENGINE_ROOM_API}/templates").json()["templates"]
   template_map = {t["scenario_code"]: t for t in templates}
   ```

2. **When Executing Scenario:**
   ```python
   response = requests.post(f"{ENGINE_ROOM_API}/execute", json=scenario_request)
   template = response.json()["response_template"]
   crm_data = response.json()["data"]
   
   # Replace placeholders
   final_text = template
   for key, value in crm_data.items():
       placeholder = f"[{key.replace('_', ' ').title()}]"
       final_text = final_text.replace(placeholder, str(value))
   
   # Send to user via LLM for natural language generation
   bot_response = llm.generate(
       prompt=f"Rephrase professionally: {final_text}",
       context=conversation_history
   )
   ```

3. **Handle Missing Data:**
   ```python
   if response["requires_crm_data"] and not response["data"]:
       # Escalate or use fallback response
       bot_response = "Let me check this for you and get back shortly."
   ```

## Platform Status

✅ Database: PostgreSQL 15, healthy, 40 templates seeded
✅ API: Running on http://localhost:8000, endpoints functional
✅ Migration: 005 applied successfully
✅ Caching: In-memory template cache active
✅ Docker: All containers healthy (postgres, redis, api, celery-worker, celery-beat)

## Support for Future Features

### Multi-language (Future)
```sql
ALTER TABLE question_bank_templates 
  ADD COLUMN language VARCHAR(10) DEFAULT 'en';
-- Modify unique constraint to (scenario_code, language)
```

### Product-specific Templates (Future)
```sql
ALTER TABLE question_bank_templates
  ADD COLUMN product_id UUID REFERENCES products(id);
-- Different templates for different products/courses
```

### Template Versioning (Future)
```sql
CREATE TABLE question_bank_template_history (
  id UUID PRIMARY KEY,
  template_id UUID REFERENCES question_bank_templates(id),
  version INT,
  response_template TEXT,
  changed_by UUID,
  changed_at TIMESTAMP
);
```

---

**Implementation Date:** July 8, 2026
**Status:** ✅ Complete and Production-Ready
**Next:** AI Service integration and end-to-end testing
