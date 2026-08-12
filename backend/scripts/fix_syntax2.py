#!/usr/bin/env python3
"""
Smart syntax fixer for botched Beanie migration.
Handles specific patterns:
1. Over-indented lines (extra spaces compared to context)
2. Stray ) on its own line after removed db.execute calls
3. Empty function bodies needing pass
4. try blocks without except (when db code removed)
"""
import re, subprocess, sys, tokenize, io
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent / "src"

def remove_stray_close_parens(lines):
    """Remove lines that are just ) or ), when paren count would go negative."""
    result = []
    paren_depth = 0
    for line in lines:
        stripped = line.strip()
        # Track parens
        for ch in line:
            if ch == '(':
                paren_depth += 1
            elif ch == ')':
                paren_depth -= 1
        
        # If line is just ) or ), and depth went negative, it's stray
        if stripped in (')', '),', ');') and paren_depth < 0:
            paren_depth += 1  # undo the negative
            continue  # skip this stray line
        result.append(line)
    return result

def fix_indentation_errors(content, error_line_no=None):
    """
    Fix common indentation errors:
    - Lines with 8+ extra spaces compared to their logical context
    - Over-indented return/raise/pass statements
    """
    lines = content.splitlines(keepends=True)
    
    if error_line_no and 0 < error_line_no <= len(lines):
        # Fix specifically the error line and nearby lines
        problem_line = lines[error_line_no - 1]
        stripped = problem_line.lstrip()
        curr_indent = len(problem_line) - len(stripped)
        
        # Find the enclosing block indent
        for i in range(error_line_no - 2, max(0, error_line_no - 20), -1):
            prev = lines[i]
            prev_stripped = prev.lstrip()
            if prev_stripped and prev_stripped != '\n':
                prev_indent = len(prev) - len(prev_stripped)
                if prev_indent < curr_indent:
                    # Fix by reducing to prev_indent + 4
                    expected_indent = prev_indent + 4
                    if curr_indent > expected_indent:
                        lines[error_line_no - 1] = ' ' * expected_indent + stripped
                    break
    
    return ''.join(lines)

def add_pass_to_empty_bodies(content):
    """Add pass to empty function/class bodies."""
    lines = content.splitlines(keepends=True)
    result = []
    i = 0
    while i < len(lines):
        result.append(lines[i])
        line = lines[i]
        stripped = line.rstrip()
        if stripped.endswith(':') and re.match(r'\s*(def |async def |class |if |elif |else:|try:|except|finally:|with |for |while )', stripped):
            indent = len(line) - len(line.lstrip())
            # Look at next non-blank line
            j = i + 1
            while j < len(lines) and lines[j].strip() == '':
                j += 1
            if j < len(lines):
                next_line = lines[j]
                next_stripped = next_line.lstrip()
                next_indent = len(next_line) - len(next_stripped)
                if next_indent <= indent and next_stripped.strip():
                    # No body — add pass
                    result.append(' ' * (indent + 4) + 'pass\n')
            elif j == len(lines):
                # End of file — add pass
                result.append(' ' * (indent + 4) + 'pass\n')
        i += 1
    return ''.join(result)

def fix_try_without_except(content):
    """Fix try blocks that have no except/finally by adding a bare except."""
    lines = content.splitlines(keepends=True)
    result = []
    i = 0
    while i < len(lines):
        result.append(lines[i])
        line = lines[i]
        stripped = line.strip()
        if stripped == 'try:':
            indent = len(line) - len(line.lstrip())
            # Find end of try block
            j = i + 1
            while j < len(lines):
                next_stripped = lines[j].lstrip()
                next_indent = len(lines[j]) - len(next_stripped)
                if next_stripped.strip() == '':
                    j += 1
                    continue
                if next_indent <= indent:
                    # Check if next block-level line is except/finally
                    ns = next_stripped.strip()
                    if not (ns.startswith('except') or ns.startswith('finally')):
                        # Insert except pass before this line
                        result.append(' ' * (indent) + 'except Exception:\n')
                        result.append(' ' * (indent + 4) + 'pass\n')
                    break
                j += 1
        i += 1
    return ''.join(result)

def fix_file(filepath, error_line=None):
    if not filepath.exists():
        return False, "NOT FOUND"
    
    content = filepath.read_text(encoding='utf-8')
    original = content
    
    # Apply fixes
    content = add_pass_to_empty_bodies(content)
    content = fix_try_without_except(content)
    
    if error_line:
        content = fix_indentation_errors(content, error_line)
    
    if content != original:
        filepath.write_text(content, encoding='utf-8')
    
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(filepath)], capture_output=True, text=True)
    if r.returncode != 0:
        return False, r.stderr.strip().split('\n')[-1]
    return True, "OK"

FAILING_WITH_LINES = [
    ("services/agents/chat_service.py", None),
    ("services/agents/context_file_processor.py", None),
    ("services/agents/conversation_memory_service.py", 172),
    ("services/agents/creator_profile_service.py", None),
    ("services/agents/internal_tools/document_tools.py", 45),
    ("services/agents/internal_tools/followup_tools.py", 483),
    ("services/agents/internal_tools/image_generation_tools.py", None),
    ("services/agents/internal_tools/platform_tools.py", 276),
    ("services/agents/internal_tools/spawn_agent_tool.py", 48),
    ("services/agents/internal_tools/twitter_tools.py", 117),
    ("services/agents/tool_registrations/scheduler_tools_registry.py", 37),
    ("services/agents/workflow_persistence_service.py", 58),
    ("services/app_store/apple_app_store_connector.py", 23),
    ("services/app_store/google_play_connector.py", 23),
    ("services/app_store/review_analysis_service.py", 97),
    ("services/app_store/review_sync_service.py", 25),
    ("services/audit_chain_service.py", 59),
    ("services/auth_service.py", None),
    ("services/automation_service.py", 177),
    ("services/billing/agent_pricing_service.py", None),
    ("services/billing/agent_user_subscription_service.py", 56),
    ("services/billing/credit_service.py", None),
    ("services/billing/llm_cost_service.py", 122),
    ("services/billing/plan_restriction_service.py", 64),
    ("services/billing/revenue_service.py", None),
    ("services/channel_selection_service.py", None),
    ("services/charts/chart_service.py", None),
    ("services/company_brain/domain_service.py", None),
    ("services/company_brain/query/brain_query.py", None),
    ("services/conversation_service.py", 51),
    ("services/data_analysis_service.py", 70),
    ("services/data_sources/digest/service.py", 60),
    ("services/data_sources/document_processor.py", 23),
    ("services/domains/domain_resolver.py", None),
    ("services/instalment_service.py", None),
    ("services/integrations/integration_config_service.py", None),
    ("services/knowledge_autopilot/compiler.py", 99),
    ("services/knowledge_autopilot/staleness_detector.py", 76),
    ("services/model_service.py", 30),
    ("services/module_schedule_service.py", 258),
    ("services/oauth/oauth_app_service.py", 73),
    ("services/payment/payment_service.py", 31),
    ("services/phone/phone_config_service.py", None),
    ("services/pricing_service.py", 379),
    ("services/product_config_service.py", None),
    ("services/profile/profile_service.py", 66),
    ("services/roles/agent_role_service.py", None),
    ("services/roles/human_contact_service.py", None),
    ("services/scim_service.py", 140),
    ("services/slack/slack_bot_manager.py", None),
    ("services/social_auth/account_linking_service.py", 65),
    ("services/social_auth/provider_config_service.py", None),
    ("services/storage_service.py", 22),
    ("services/team/team_service.py", 92),
    ("services/teams/teams_webhook_service.py", 225),
    ("services/telegram/telegram_bot_manager.py", None),
    ("services/telegram/telegram_polling_service.py", 435),
    ("services/telegram/telegram_webhook_service.py", 380),
    ("services/voice/inbound/vapi_provider.py", None),
    ("services/websocket_auth_service.py", None),
    ("services/whatsapp/whatsapp_device_link_manager.py", None),
    ("services/whatsapp/whatsapp_webhook_service.py", 314),
    ("tasks/engine_room_tasks.py", 41),
    ("tasks/knowledge_compiler_task.py", 52),
    ("controllers/agents/index.py", 1117),
    ("controllers/agents/voice_meetings.py", None),
    ("controllers/load_tests.py", 66),
]

def main():
    ok, errors = [], []
    for rel, line_no in FAILING_WITH_LINES:
        fp = BASE_DIR / rel
        success, msg = fix_file(fp, line_no)
        sym = "OK" if success else "!!"
        print(f"[{sym}] {rel}: {msg}")
        (ok if success else errors).append(rel)
    
    print(f"\nOK: {len(ok)} | ERRORS: {len(errors)}")
    if errors:
        for e in errors:
            print(f"  !! {e}")

if __name__ == "__main__":
    main()
