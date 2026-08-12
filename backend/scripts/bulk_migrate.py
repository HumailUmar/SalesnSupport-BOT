#!/usr/bin/env python3
"""
Bulk Beanie migration script.
Handles mechanical fixes across all broken files.
Run from backend/ directory:  python scripts/bulk_migrate.py
"""
import re, os, subprocess, sys
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent / "src"

BROKEN_FILES = [
    "controllers/agents/index.py","controllers/agents/voice_meetings.py","controllers/load_tests.py",
    "services/agents/internal_tools/platform_tools.py","services/voice/inbound/vapi_provider.py",
    "services/agents/agent_lens_service.py","services/agents/implementations/ghostwriter_agent.py",
    "services/agents/implementations/rag_agent.py","services/agents/internal_tools/document_tools.py",
    "services/agents/llm_config_service.py","services/app_store/review_analysis_service.py",
    "services/company_brain/query/brain_query.py","services/slack/slack_bot_manager.py",
    "services/slack/slack_event_service.py","services/slack/slack_message_handler.py",
    "services/slack/slack_socket_service.py","services/teams/teams_webhook_service.py",
    "services/telegram/telegram_bot_manager.py","services/telegram/telegram_polling_service.py",
    "services/telegram/telegram_webhook_service.py","services/whatsapp/whatsapp_device_link_manager.py",
    "services/whatsapp/whatsapp_webhook_service.py","tasks/engine_room_tasks.py",
    "tasks/knowledge_compiler_task.py","controllers/oauth/tokens.py","controllers/rate_my_life.py",
    "controllers/social_auth.py","controllers/teams.py","controllers/teams_bots.py",
    "controllers/test_runs.py","controllers/whatsapp_bots.py","controllers/widgets.py",
    "services/activity/activity_log_service.py","services/agents/agent_loader_service.py",
    "services/agents/agent_public_profile_service.py","services/agents/agent_trace_service.py",
    "services/agents/agent_version_service.py","services/agents/chat_service.py",
    "services/agents/context_file_processor.py","services/agents/conversation_memory_service.py",
    "services/agents/creator_profile_service.py","services/agents/internal_tools/data_pipeline_tools.py",
    "services/agents/internal_tools/followup_tools.py","services/agents/internal_tools/image_generation_tools.py",
    "services/agents/internal_tools/spawn_agent_tool.py","services/agents/internal_tools/twitter_tools.py",
    "services/agents/seed_template_agents.py","services/agents/tool_registrations/scheduler_tools_registry.py",
    "services/agents/workflow_persistence_service.py","services/app_store/apple_app_store_connector.py",
    "services/app_store/google_play_connector.py","services/app_store/review_sync_service.py",
    "services/audit_chain_service.py","services/auth_service.py","services/automation_service.py",
    "services/billing/agent_pricing_service.py","services/billing/agent_user_subscription_service.py",
    "services/billing/credit_service.py","services/billing/llm_cost_service.py",
    "services/billing/plan_restriction_service.py","services/billing/revenue_service.py",
    "services/billing/usage_tracking_service.py","services/channel_selection_service.py",
    "services/charts/chart_service.py","services/company_brain/domain_service.py",
    "services/conversation_service.py","services/data_analysis_service.py",
    "services/data_sources/digest/service.py","services/data_sources/document_processor.py",
    "services/domains/domain_resolver.py","services/instalment_service.py",
    "services/integrations/integration_config_service.py","services/knowledge_autopilot/compiler.py",
    "services/knowledge_autopilot/health_reporter.py","services/knowledge_autopilot/staleness_detector.py",
    "services/model_service.py","services/module_schedule_service.py","services/oauth/oauth_app_service.py",
    "services/payment/payment_service.py","services/phone/phone_config_service.py",
    "services/pricing_service.py","services/product_config_service.py","services/profile/profile_service.py",
    "services/roles/agent_role_service.py","services/roles/human_contact_service.py","services/scim_service.py",
    "services/social_auth/account_linking_service.py","services/social_auth/provider_config_service.py",
    "services/storage_service.py","services/team/team_service.py","services/websocket_auth_service.py",
    "controllers/agents/knowledge_bases.py","controllers/agents/landing_page.py","controllers/agents/llm_configs.py",
    "controllers/agents/mcp_servers.py","controllers/agents/outputs.py","controllers/agents/public.py",
    "controllers/agents/share_public.py","controllers/agents/sub_agents.py","controllers/agents/war_room.py",
    "controllers/agents/webhooks.py","controllers/billing.py","controllers/bot_workers.py","controllers/charts.py",
    "controllers/console/auth.py","controllers/console/gdpr.py","controllers/console/saml_sso.py",
    "controllers/dashboard_controller.py","controllers/data_sources.py","controllers/database_connections.py",
    "controllers/engine_room_health.py","controllers/integration_configs.py","controllers/kb_webhooks.py",
    "controllers/knowledge_autopilot.py","controllers/knowledge_bases.py","controllers/monitoring_integrations.py",
    "controllers/oauth/apps.py","controllers/oauth/base.py","controllers/oauth/clickup.py","controllers/oauth/github.py",
    "controllers/oauth/gitlab.py","controllers/oauth/google.py","controllers/oauth/jira.py","controllers/oauth/linkedin.py",
    "controllers/oauth/micromobility.py","controllers/oauth/slack.py","controllers/oauth/twitter.py",
    "controllers/oauth/zendesk.py","controllers/oauth/zoho.py","controllers/oauth/zoom.py",
    "controllers/recall_webhooks.py","controllers/slack_bots.py","controllers/tools.py",
]

def remove_migration_block(content):
    content = re.sub(r'^# MIGRATION STATUS: Partially migrated\s*\n(?:# [^\n]*\n)*(?:\n)?', '', content, flags=re.MULTILINE)
    content = re.sub(r'^# TODO: Complex query migration needed[^\n]*\n', '', content, flags=re.MULTILINE)
    content = re.sub(r'^\s*# CONVERTED: Beanie[^\n]*\n', '', content, flags=re.MULTILINE)
    return content

def remove_sqlalchemy_imports(content):
    lines = content.splitlines(keepends=True)
    out = []
    for line in lines:
        stripped = line.strip()
        if (stripped.startswith('from sqlalchemy') or
            stripped.startswith('import sqlalchemy') or
            stripped.startswith('from src.core.database import')):
            continue
        out.append(line)
    return ''.join(out)

def fix_is_none(content):
    return re.sub(r'\.is_\(None\)', ' == None  # noqa: E711', content)

def fix_db_syntax_errors(content):
    # Fix "db: ," - literal syntax error from botched migration
    content = re.sub(r',\s*db\s*:\s*,', ',', content)
    content = re.sub(r'\(\s*db\s*:\s*,', '(', content)
    content = re.sub(r'db\s*:\s*,\s*', '', content)
    return content

def fix_async_session_params(content):
    # Remove db: AsyncSession = Depends(get_async_db)
    content = re.sub(r',?\s*\bdb\s*:\s*AsyncSession\s*=\s*Depends\(\s*get_async_db\s*\)', '', content)
    content = re.sub(r',?\s*\bdb\s*:\s*AsyncSession\s*=\s*Depends\(\s*get_db\s*\)', '', content)
    return content

def fix_models_import(content):
    # from src.models.X import Y -> from src.models_mongo.X import Y
    content = re.sub(r'from src\.models\.', 'from src.models_mongo.', content)
    # from ...models.X import Y -> from src.models_mongo.X import Y (relative)
    content = re.sub(r'from \.\.\.models\.', 'from src.models_mongo.', content)
    content = re.sub(r'from \.\.models\.', 'from src.models_mongo.', content)
    return content

def process_file(filepath):
    if not filepath.exists():
        return False, "NOT FOUND"
    try:
        content = filepath.read_text(encoding='utf-8')
    except Exception as e:
        return False, f"READ ERR: {e}"
    
    original = content
    content = remove_migration_block(content)
    content = remove_sqlalchemy_imports(content)
    content = fix_is_none(content)
    content = fix_db_syntax_errors(content)
    content = fix_async_session_params(content)
    content = fix_models_import(content)
    
    if content != original:
        try:
            filepath.write_text(content, encoding='utf-8')
        except Exception as e:
            return False, f"WRITE ERR: {e}"
    
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(filepath)], capture_output=True, text=True)
    if r.returncode != 0:
        err = r.stderr.strip().split('\n')[-1]
        return False, f"COMPILE: {err}"
    
    changed = "changed" if content != original else "no-change"
    return True, changed

def main():
    files = sorted(set(BROKEN_FILES))
    ok, errors = [], []
    for rel in files:
        fp = BASE_DIR / rel
        success, msg = process_file(fp)
        sym = "OK" if success else "!!"
        print(f"[{sym}] {rel}: {msg}")
        (ok if success else errors).append((rel, msg))
    
    print(f"\nTotal: {len(files)} | OK: {len(ok)} | ERRORS: {len(errors)}")
    if errors:
        print("\nFiles still needing manual fix:")
        for p, m in errors:
            print(f"  {p}: {m}")

if __name__ == "__main__":
    main()
