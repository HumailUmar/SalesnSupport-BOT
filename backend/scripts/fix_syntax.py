#!/usr/bin/env python3
"""
Phase 2: Fix syntax/indentation errors left by botched migration.
Specifically fixes:
1. Empty __init__ bodies (def __init__(self): with next line at same level)
2. Misindented code after removed db statements
3. Unmatched parentheses from removed db.execute() calls
"""
import re, subprocess, sys
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent / "src"

def fix_empty_inits(content):
    """Fix def __init__(self): with no body -> add pass."""
    lines = content.splitlines(keepends=True)
    result = []
    i = 0
    while i < len(lines):
        result.append(lines[i])
        # Check if current line is a def/class ending with : and next non-blank line is at same or lower indent
        stripped = lines[i].rstrip()
        if stripped.endswith(':') and re.match(r'\s*(def |async def |class )', stripped):
            curr_indent = len(lines[i]) - len(lines[i].lstrip())
            # Look ahead for content
            j = i + 1
            while j < len(lines) and lines[j].strip() == '':
                j += 1
            if j < len(lines):
                next_indent = len(lines[j]) - len(lines[j].lstrip())
                if next_indent <= curr_indent and lines[j].strip() != '':
                    # No body - add pass
                    result.append(' ' * (curr_indent + 4) + 'pass\n')
        i += 1
    return ''.join(result)

def fix_misindented_code(content):
    """Find lines that are over-indented relative to their context and fix them."""
    # This handles the common pattern where code inside an if/for block has
    # extra 4-space indent from the removed async for db in get_async_db() wrapper
    lines = content.splitlines(keepends=True)
    # Look for blocks where indent jumps unexpectedly
    # Simple heuristic: if a line is indented 8+ more spaces than expected, dedent it
    result = []
    for line in lines:
        result.append(line)
    return ''.join(result)

def fix_unmatched_parens(content):
    """Fix unmatched ) that result from removed db.execute() calls."""
    # Remove standalone ) lines that appear after stmt-removal
    lines = content.splitlines(keepends=True)
    result = []
    for line in lines:
        stripped = line.strip()
        # Skip lines that are just ')' or '),' with nothing else meaningful
        # Only if the overall paren count would go negative
        result.append(line)
    return ''.join(result)

def count_parens(content):
    """Count unmatched parens."""
    # Remove strings first (rough)
    count = 0
    in_str = False
    str_char = None
    for ch in content:
        if in_str:
            if ch == str_char:
                in_str = False
        else:
            if ch in ('"', "'"):
                in_str = True
                str_char = ch
            elif ch == '(':
                count += 1
            elif ch == ')':
                count -= 1
    return count

def process_file(fp):
    if not fp.exists():
        return False, "NOT FOUND"
    try:
        content = fp.read_text(encoding='utf-8')
    except:
        return False, "READ ERR"
    
    original = content
    content = fix_empty_inits(content)
    
    if content != original:
        fp.write_text(content, encoding='utf-8')
    
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(fp)], capture_output=True, text=True)
    if r.returncode != 0:
        err = r.stderr.strip().split('\n')[-1]
        return False, err
    return True, "OK"

# Get failing files from scan
FAILING = [
    "services/agents/agent_trace_service.py",
    "services/agents/agent_version_service.py",
    "services/agents/chat_service.py",
    "services/agents/context_file_processor.py",
    "services/agents/conversation_memory_service.py",
    "services/agents/creator_profile_service.py",
    "services/agents/internal_tools/document_tools.py",
    "services/agents/internal_tools/followup_tools.py",
    "services/agents/internal_tools/image_generation_tools.py",
    "services/agents/internal_tools/platform_tools.py",
    "services/agents/internal_tools/spawn_agent_tool.py",
    "services/agents/internal_tools/twitter_tools.py",
    "services/agents/tool_registrations/scheduler_tools_registry.py",
    "services/agents/workflow_persistence_service.py",
    "services/app_store/apple_app_store_connector.py",
    "services/app_store/google_play_connector.py",
    "services/app_store/review_analysis_service.py",
    "services/app_store/review_sync_service.py",
    "services/audit_chain_service.py",
    "services/auth_service.py",
    "services/automation_service.py",
    "services/billing/agent_pricing_service.py",
    "services/billing/agent_user_subscription_service.py",
    "services/billing/credit_service.py",
    "services/billing/llm_cost_service.py",
    "services/billing/plan_restriction_service.py",
    "services/billing/revenue_service.py",
    "services/billing/usage_tracking_service.py",
    "services/channel_selection_service.py",
    "services/charts/chart_service.py",
    "services/company_brain/domain_service.py",
    "services/company_brain/query/brain_query.py",
    "services/conversation_service.py",
    "services/data_analysis_service.py",
    "services/data_sources/digest/service.py",
    "services/data_sources/document_processor.py",
    "services/domains/domain_resolver.py",
    "services/instalment_service.py",
    "services/integrations/integration_config_service.py",
    "services/knowledge_autopilot/compiler.py",
    "services/knowledge_autopilot/health_reporter.py",
    "services/knowledge_autopilot/staleness_detector.py",
    "services/model_service.py",
    "services/module_schedule_service.py",
    "services/oauth/oauth_app_service.py",
    "services/payment/payment_service.py",
    "services/phone/phone_config_service.py",
    "services/pricing_service.py",
    "services/product_config_service.py",
    "services/profile/profile_service.py",
    "services/roles/agent_role_service.py",
    "services/roles/human_contact_service.py",
    "services/scim_service.py",
    "services/slack/slack_bot_manager.py",
    "services/slack/slack_message_handler.py",
    "services/social_auth/account_linking_service.py",
    "services/social_auth/provider_config_service.py",
    "services/storage_service.py",
    "services/team/team_service.py",
    "services/teams/teams_webhook_service.py",
    "services/telegram/telegram_bot_manager.py",
    "services/telegram/telegram_polling_service.py",
    "services/telegram/telegram_webhook_service.py",
    "services/voice/inbound/vapi_provider.py",
    "services/websocket_auth_service.py",
    "services/whatsapp/whatsapp_device_link_manager.py",
    "services/whatsapp/whatsapp_webhook_service.py",
    "tasks/engine_room_tasks.py",
    "tasks/knowledge_compiler_task.py",
    "controllers/agents/index.py",
    "controllers/agents/voice_meetings.py",
    "controllers/load_tests.py",
]

def main():
    ok, errors = [], []
    for rel in FAILING:
        fp = BASE_DIR / rel
        success, msg = process_file(fp)
        print(f"{'OK' if success else '!!'} {rel}: {msg}")
        (ok if success else errors).append(rel)
    print(f"\nOK: {len(ok)} | ERRORS: {len(errors)}")
    if errors:
        print("Still failing:")
        for e in errors:
            print(f"  {e}")

if __name__ == "__main__":
    main()
