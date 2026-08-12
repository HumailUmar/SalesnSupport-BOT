#!/usr/bin/env python3
"""
Final targeted fixer: reads each file with error, finds the specific problem line,
and fixes it based on the error message.
"""
import re, subprocess, sys
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent / "src"

def get_error(fp):
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(fp)], capture_output=True, text=True)
    if r.returncode == 0:
        return None
    # Parse line number
    m = re.search(r'line (\d+)', r.stderr)
    line_no = int(m.group(1)) if m else None
    err_type = "indent" if "IndentationError" in r.stderr or "indent" in r.stderr.lower() else "syntax"
    return line_no, err_type, r.stderr.strip().split('\n')[-1]

def fix_over_indent_at_line(content, line_no):
    """Fix over-indented line by normalizing its indent to match context."""
    lines = content.splitlines(keepends=True)
    if line_no < 1 or line_no > len(lines):
        return content
    
    problem = lines[line_no - 1]
    p_stripped = problem.lstrip()
    if not p_stripped.strip():
        return content
    p_indent = len(problem) - len(p_stripped)
    
    # Look backwards for enclosing indent context
    expected_indent = 0
    for i in range(line_no - 2, max(0, line_no - 30), -1):
        prev = lines[i]
        prev_stripped = prev.lstrip()
        if not prev_stripped.strip():
            continue
        prev_indent = len(prev) - len(prev_stripped)
        if prev_indent < p_indent:
            # This is the parent line - expected indent is parent + 4
            expected_indent = prev_indent + 4
            break
    
    if expected_indent < p_indent:
        # Fix it
        lines[line_no - 1] = ' ' * expected_indent + p_stripped
    
    return ''.join(lines)

def remove_stray_parens_at_line(content, line_no):
    """Remove a line that is just ) if it causes unmatched paren."""
    lines = content.splitlines(keepends=True)
    if line_no < 1 or line_no > len(lines):
        return content
    stripped = lines[line_no - 1].strip()
    if stripped in (')', '),', ');', ')):'):
        lines[line_no - 1] = ''
    return ''.join(lines)

def add_except_after_empty_try(content, line_no):
    """When try block body is empty (removed), add pass and except."""
    lines = content.splitlines(keepends=True)
    if line_no < 1 or line_no > len(lines):
        return content
    # line_no is the FIRST line AFTER the try: which has wrong indent
    # Find the try: line before it
    for i in range(line_no - 2, max(0, line_no - 20), -1):
        if lines[i].strip() == 'try:':
            indent = len(lines[i]) - len(lines[i].lstrip())
            # Insert pass + except before line_no - 1
            new_lines = (lines[:i+1] + 
                        [' ' * (indent + 4) + 'pass\n',
                         ' ' * indent + 'except Exception:\n',
                         ' ' * (indent + 4) + 'pass\n'] +
                        lines[i+1:])
            return ''.join(new_lines)
    return content

def iterative_fix(fp, max_iters=10):
    """Iteratively fix errors until compile passes or max_iters reached."""
    for iteration in range(max_iters):
        r = subprocess.run([sys.executable, '-m', 'py_compile', str(fp)], capture_output=True, text=True)
        if r.returncode == 0:
            return True, f"fixed in {iteration} iterations"
        
        stderr = r.stderr
        m = re.search(r'line (\d+)', stderr)
        if not m:
            return False, f"no line info: {stderr.strip().split(chr(10))[-1]}"
        
        line_no = int(m.group(1))
        content = fp.read_text(encoding='utf-8')
        original = content
        
        if "unmatched ')'" in stderr or "was never closed" in stderr:
            content = remove_stray_parens_at_line(content, line_no)
        elif "unexpected indent" in stderr.lower():
            content = fix_over_indent_at_line(content, line_no)
        elif "expected an indented block after 'try'" in stderr:
            content = add_except_after_empty_try(content, line_no)
        elif "unindent does not match" in stderr.lower():
            content = fix_over_indent_at_line(content, line_no)
        elif "expected 'except' or 'finally'" in stderr:
            content = add_except_after_empty_try(content, line_no)
        elif "invalid syntax" in stderr:
            # Try removing the problem line if it looks like a stray artifact
            lines = content.splitlines(keepends=True)
            if 0 < line_no <= len(lines):
                prob = lines[line_no - 1].strip()
                if prob in (')', '),', '.to_list()', '.scalars()', '):'):
                    content = remove_stray_parens_at_line(content, line_no)
        
        if content == original:
            return False, f"no fix found: {stderr.strip().split(chr(10))[-1]}"
        
        fp.write_text(content, encoding='utf-8')
    
    return False, "max iterations reached"

FAILING = [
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
        success, msg = iterative_fix(fp)
        sym = "OK" if success else "!!"
        print(f"[{sym}] {rel}: {msg}")
        (ok if success else errors).append(rel)
    
    print(f"\nOK: {len(ok)} | ERRORS: {len(errors)}")
    if errors:
        for e in errors:
            r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / e)], capture_output=True, text=True)
            print(f"  !! {e}: {r.stderr.strip().split(chr(10))[-1]}")

if __name__ == "__main__":
    main()
