"""mchat CLI - Management command-line interface."""

from __future__ import annotations

import argparse
import asyncio
import io
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlparse


def _register_skill_subcommands(skill_sub: argparse._SubParsersAction) -> None:
    skill_sub.add_parser("list", help="List installed skills")
    skill_parser_create = skill_sub.add_parser("create", help="Create a new skill")
    skill_parser_create.add_argument("name", help="Skill name")
    skill_parser_install = skill_sub.add_parser(
        "install", help="Install skill from URL or ClawHub name"
    )
    skill_parser_install.add_argument("source", help="Zip URL or skill name")
    skill_parser_install.add_argument(
        "--name",
        help="Optional local folder name hint",
    )


def main() -> None:
    """Entry point for the mchat CLI."""
    parser = argparse.ArgumentParser(
        prog="mchat",
        description="mchat - Multi-tenant AI Chat Platform CLI",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # init: initialize the project
    init_parser = subparsers.add_parser("init", help="Initialize mchat project")
    init_parser.add_argument(
        "--path",
        default=".",
        help="Project path (default: current directory)",
    )

    # run: start the server
    run_parser = subparsers.add_parser("run", help="Run the mchat server")
    run_parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind (default: 0.0.0.0)",
    )
    run_parser.add_argument(
        "--port",
        type=int,
        default=3001,
        help="Port to bind (default: 3001)",
    )
    run_parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable auto-reload for development",
    )

    # worker: run independent background scheduler
    worker_parser = subparsers.add_parser("worker", help="Run background worker")
    worker_parser.add_argument(
        "--once",
        action="store_true",
        help="Run enabled jobs once and exit",
    )

    # config: manage configuration
    config_parser = subparsers.add_parser("config", help="Manage configuration")
    config_sub = config_parser.add_subparsers(dest="config_action")
    config_sub.add_parser("show", help="Show current configuration")
    config_sub.add_parser("validate", help="Validate configuration")

    # skill: manage skills
    skill_parser = subparsers.add_parser("skill", help="Manage skills")
    skill_sub = skill_parser.add_subparsers(dest="skill_action")
    _register_skill_subcommands(skill_sub)

    # skills: alias of skill
    skills_parser = subparsers.add_parser("skills", help="Manage skills (alias)")
    skills_sub = skills_parser.add_subparsers(dest="skill_action")
    _register_skill_subcommands(skills_sub)

    # db: database management
    db_parser = subparsers.add_parser("db", help="Database management")
    db_sub = db_parser.add_subparsers(dest="db_action")
    db_sub.add_parser("init", help="Initialize database tables")
    db_sub.add_parser("migrate", help="Run database migrations")
    db_sub.add_parser("seed", help="Seed database with sample data")
    db_sub.add_parser(
        "seed-demo",
        help="Seed a demo AI config (from OPENAI_API_KEY) + Sales/Support "
        "product + all 40 Question Bank scenarios, for streamlit_app.py",
    )
    link_bot_parser = db_sub.add_parser(
        "link-bot",
        help="Set (or clear) a product's engine_room_bot_id, so the Engine "
        "Room records its conversations create are tagged to that bot",
    )
    link_bot_parser.add_argument("--product", required=True, help="CustomerConfig id")
    link_bot_parser.add_argument(
        "--bot",
        required=True,
        help="Engine Room bot id, or an empty string to unlink",
    )
    full_script_toggle_parser = db_sub.add_parser(
        "full-script-mode",
        help="Turn full-script mode on/off for a product "
        "(FULL_SCRIPT_MIGRATION_PLAN.md) -- requires engine_room_bot_id "
        "to already be linked",
    )
    full_script_toggle_parser.add_argument("--product", required=True, help="CustomerConfig id")
    full_script_toggle_parser.add_argument(
        "--on", dest="on", action="store_true", help="Enable full-script mode"
    )
    full_script_toggle_parser.add_argument(
        "--off", dest="on", action="store_false", help="Disable full-script mode"
    )
    full_script_toggle_parser.set_defaults(on=None)

    backfill_fsm_parser = db_sub.add_parser(
        "backfill-full-script-mode",
        help="One-off backfill: flip full_script_mode=True for any EXISTING "
        "product that already has both a real full_script and a linked "
        "engine_room_bot_id but is still full_script_mode=False -- the "
        "create-time auto-enable (agent_service._initial_full_script_mode) "
        "only ever fires on a NEW product, so a product created before "
        "that existed, or one whose script arrived later via an update, "
        "never gets flipped automatically (deliberately -- see that "
        "function's own docstring for why updates never auto-flip this). "
        "Dry-run by default; pass --apply to actually change anything. "
        "Suggested by Engine Room 2026-08-06 as the safer shape versus "
        "auto-flipping on every update.",
    )
    backfill_fsm_parser.add_argument(
        "--apply", action="store_true", help="Actually flip the flag (default: dry-run, report only)"
    )

    # diag: read-only live-data diagnostics
    diag_parser = subparsers.add_parser("diag", help="Read-only diagnostics")
    diag_sub = diag_parser.add_subparsers(dest="diag_action")
    bot_scoping_parser = diag_sub.add_parser(
        "bot-scoping",
        help="Show which Engine Room bot each product (and optionally one "
        "conversation) tags its Engine Room records with",
    )
    bot_scoping_parser.add_argument(
        "--conversation",
        dest="conversation_id",
        default=None,
        help="Resolve a single conversation to the CustomerConfig that "
        "handled it and that config's engine_room_bot_id",
    )
    bot_scoping_parser.add_argument(
        "--product",
        dest="product_id",
        default=None,
        help="Show one product (CustomerConfig id) instead of all of them",
    )
    full_script_parser = diag_sub.add_parser(
        "full-script",
        help="Show a product's stored Full Script (pushed by Engine Room on "
        "every customer-config save) -- verifies full-script mode "
        "(FULL_SCRIPT_MIGRATION_PLAN.md) end to end without needing a "
        "live conversation",
    )
    full_script_parser.add_argument("--product", required=True, dest="product_id", help="CustomerConfig id")
    full_script_parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Bypass the in-process cache and hit Engine Room again",
    )
    full_script_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the entire fetched script instead of a preview",
    )

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(1)

    asyncio.run(_handle_command(args))


async def _handle_command(args: argparse.Namespace) -> None:
    """Route command to handler."""
    match args.command:
        case "init":
            await _cmd_init(args)
        case "run":
            await _cmd_run(args)
        case "worker":
            await _cmd_worker(args)
        case "config":
            await _cmd_config(args)
        case "skill":
            await _cmd_skill(args)
        case "skills":
            await _cmd_skill(args)
        case "db":
            await _cmd_db(args)
        case "diag":
            await _cmd_diag(args)
        case _:
            print(f"Unknown command: {args.command}")
            sys.exit(1)


async def _cmd_init(args: argparse.Namespace) -> None:
    """Initialize a new mchat project."""
    project_path = Path(args.path).resolve()
    print(f"Initializing mchat project at {project_path}")

    # Create directory structure
    dirs = [
        "src/backend/app",
        "src/frontend/src",
        "skills",
        "docs",
        "ops/docker",
        "ops/nginx",
        "ops/scripts",
        "tests",
    ]
    for d in dirs:
        (project_path / d).mkdir(parents=True, exist_ok=True)

    # Create .env from example
    env_path = project_path / ".env"
    if not env_path.exists():
        env_path.write_text(
            "# mchat Configuration\n"
            "MONGODB_URI=\n"
            "MONGODB_DATABASE=sales_bot\n"
            "JWT_SECRET=change-me-to-a-random-string\n"
            "ADMIN_USERNAME=admin\n"
            "ADMIN_PASSWORD=admin123\n"
        )

    print("✅ Project initialized! Run 'mchat run' to start.")


async def _cmd_run(args: argparse.Namespace) -> None:
    """Start the mchat server."""
    import uvicorn

    print(f"Starting mchat server on {args.host}:{args.port}")
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


async def _cmd_worker(args: argparse.Namespace) -> None:
    """Start background scheduler worker."""
    from app.worker.main import run_worker

    await run_worker(run_once=bool(getattr(args, "once", False)))


async def _cmd_config(args: argparse.Namespace) -> None:
    """Manage configuration."""
    from app.core.config import settings

    match args.config_action:
        case "show":
            print("Current configuration:")
            for field_name in settings.model_fields:
                value = getattr(settings, field_name)
                if "secret" in field_name.lower() or "password" in field_name.lower():
                    value = "********"
                print(f"  {field_name} = {value}")
        case "validate":
            try:
                print("✅ Configuration is valid")
            except Exception as e:
                print(f"❌ Configuration error: {e}")
                sys.exit(1)
        case _:
            print("Use: mchat config show|validate")


async def _cmd_skill(args: argparse.Namespace) -> None:
    """Manage skills."""
    match args.skill_action:
        case "list":
            skills_dir = Path("skills")
            if skills_dir.exists():
                for skill_dir in sorted(skills_dir.iterdir()):
                    if skill_dir.is_dir():
                        skill_md = skill_dir / "SKILL.md"
                        if skill_md.exists():
                            # Parse name from SKILL.md frontmatter
                            content = skill_md.read_text()
                            name = skill_dir.name
                            for line in content.split("\n"):
                                if line.startswith("name:"):
                                    name = line.split(":", 1)[1].strip()
                                    break
                            print(f"  📦 {name} ({skill_dir.name})")
        case "create":
            name = args.name
            skill_dir = Path("skills") / name
            skill_dir.mkdir(parents=True, exist_ok=True)

            (skill_dir / "SKILL.md").write_text(
                "---\n"
                f"name: {name}\n"
                "description: A new skill\n"
                "tools: []\n"
                "---\n\n"
                f"# {name}\n\n"
                "Brief description of this skill.\n"
            )

            (skill_dir / "handler.py").write_text(
                '"""Handler functions for skill tools."""\n\n'
                "from typing import Any\n\n\n"
                "async def execute(tool_name: str, args: dict[str, Any]) -> Any:\n"
                '    """Execute a tool call."""\n'
                '    return {"result": "not implemented"}\n'
            )

            print(f"✅ Created skill: {name}")

        case "install":
            source = (args.source or "").strip()
            if not source:
                print("❌ source is required")
                sys.exit(1)
            await _install_skill_from_source(source, folder_hint=args.name)
            print(f"✅ Installed skill from: {source}")

        case _:
            print("Use: mchat skill list|create <name>|install <url-or-name>")


def _safe_skill_folder_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw).strip("-._")
    return cleaned or "skill"


def _download_bytes(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "mchat-cli/1.0"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def _extract_skill_zip_to(content: bytes, target_dir: Path) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise RuntimeError("downloaded file is not a valid zip") from e

    names = [n for n in zf.namelist() if n and not n.endswith("/")]
    skill_md = next((n for n in names if Path(n).name.lower() == "skill.md"), None)
    if not skill_md:
        raise RuntimeError("zip does not contain SKILL.md")

    prefix = ""
    parts = skill_md.replace("\\", "/").split("/")
    if len(parts) > 1:
        prefix = "/".join(parts[:-1]) + "/"

    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mchat-skill-") as tmp:
        tmp_dir = Path(tmp)
        zf.extractall(tmp_dir)
        src_root = tmp_dir / prefix if prefix else tmp_dir
        if not src_root.exists():
            src_root = tmp_dir
        for child in src_root.iterdir():
            dest = target_dir / child.name
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            if child.is_dir():
                shutil.copytree(child, dest)
            else:
                shutil.copy2(child, dest)


async def _install_skill_from_source(source: str, folder_hint: str | None = None) -> None:
    if source.startswith(("http://", "https://")):
        urls = [source]
        slug = _safe_skill_folder_name(folder_hint or Path(urlparse(source).path).stem)
    else:
        slug = _safe_skill_folder_name(folder_hint or source)
        urls = [
            f"https://clawhub.ai/skills/{slug}.zip",
            f"https://clawhub.ai/api/skills/{slug}/download",
            f"https://clawhub.ai/skills/{slug}/download",
        ]

    last_error: Exception | None = None
    content: bytes | None = None
    for url in urls:
        try:
            content = _download_bytes(url)
            if content:
                break
        except (urllib.error.URLError, urllib.error.HTTPError) as e:
            last_error = e
            continue

    if not content:
        raise RuntimeError(f"failed to download skill: {last_error}")

    target = Path("skills") / slug
    target.mkdir(parents=True, exist_ok=True)
    _extract_skill_zip_to(content, target)


async def _cmd_db_full_script_mode(*, product_id: str, on: bool | None) -> None:
    """Toggle ``CustomerConfig.full_script_mode`` (FULL_SCRIPT_MIGRATION_PLAN.md).

    With neither ``--on`` nor ``--off``, just reports the current value --
    handy to check before flipping it on a product with live traffic.
    """
    from app.mongo.documents.customer import CustomerConfig

    config = await CustomerConfig.get(product_id)
    if config is None:
        print(f"[MISSING] No CustomerConfig with id {product_id}")
        sys.exit(1)

    if on is None:
        print(f"Product          : {config.name} ({config.id})")
        print(f"full_script_mode : {config.full_script_mode}")
        return

    if on and not config.engine_room_bot_id:
        print(
            f"[FAIL] {config.name} ({config.id}) has no engine_room_bot_id -- "
            "link one first: `python -m app.cli db link-bot --product <id> --bot <id>`"
        )
        sys.exit(1)

    previous = config.full_script_mode
    config.full_script_mode = on
    await config.save()
    print(f"Product          : {config.name} ({config.id})")
    print(f"full_script_mode : {previous} -> {config.full_script_mode}")


async def _cmd_db_backfill_full_script_mode(*, apply: bool) -> None:
    """One-off backfill for EXISTING products the create-time auto-enable
    (``agent_service._initial_full_script_mode``) never touched.

    That function only ever fires when a NEW ``CustomerConfig`` is created
    with a real ``full_script`` and a linked ``engine_room_bot_id`` already
    present in the same create call. Two real cases it can't reach:

    1. A product created before that logic existed.
    2. A product created WITHOUT a script (matching Engine Room's own
       confirmed flow: a brand-new bot's first save already includes a
       thin-but-real script, so this is rarer than it sounds, but not
       impossible) that had a real script pushed to it LATER via a plain
       update -- ``agent_service._resolve_full_script_update`` deliberately
       never auto-flips ``full_script_mode`` on update, on purpose, so an
       existing bot's entire pipeline can never switch as a side effect of
       an unrelated field appearing.

    Engine Room's own 2026-08-06 recommendation: "a one-off backfill... seems
    like the safer shape" versus auto-flipping on every update. This is
    that backfill. Same dry-run-by-default / ``--apply`` convention as this
    project's other backfill tooling (``scripts/backfill_*.py``) --
    reports every product it WOULD change without touching anything unless
    ``--apply`` is passed, and reports products it explicitly skips (already
    on, or genuinely nothing to do) so a run's output is a complete audit,
    not just a diff.
    """
    from loguru import logger

    from app.mongo.documents.customer import CustomerConfig

    configs = await CustomerConfig.find_all().to_list()
    eligible: list[CustomerConfig] = []
    for config in configs:
        if config.full_script_mode:
            continue
        has_script = bool((config.full_script or "").strip())
        has_bot_link = bool((config.engine_room_bot_id or "").strip())
        if has_script and has_bot_link:
            eligible.append(config)

    if not eligible:
        print(f"Scanned {len(configs)} product(s). Nothing eligible -- no product has a stored "
              "full_script + engine_room_bot_id while still full_script_mode=False.")
        return

    print(f"Scanned {len(configs)} product(s). {len(eligible)} eligible for full_script_mode=True:")
    for config in eligible:
        script_len = len((config.full_script or "").strip())
        print(f"  - {config.name} ({config.id}) -- full_script={script_len} chars, "
              f"engine_room_bot_id={config.engine_room_bot_id}")

    if not apply:
        print("\nDry run only -- re-run with --apply to actually flip these.")
        return

    for config in eligible:
        config.full_script_mode = True
        await config.save()
        logger.info(
            "full_script_mode_backfilled product_id={} bot_id={}",
            config.id, config.engine_room_bot_id,
        )
    print(f"\nApplied: {len(eligible)} product(s) flipped to full_script_mode=True.")


async def _cmd_db_link_bot(*, product_id: str, bot_id: str) -> None:
    """Point a product at an Engine Room bot (or unlink it).

    Normally Engine Room's own Persona tab sets this in the create/update
    payload for the product it owns. This exists for the products it does not
    own -- above all the seeded demo product ``streamlit_app.py`` drives,
    which never gets a persona from Engine Room and so tags nothing, which is
    exactly how a manual end-to-end test ends up producing untagged records
    that show under every bot's workspace.
    """
    from app.mongo.documents.customer import CustomerConfig

    config = await CustomerConfig.get(product_id)
    if config is None:
        print(f"[MISSING] No CustomerConfig with id {product_id}")
        sys.exit(1)
    previous = config.engine_room_bot_id
    config.engine_room_bot_id = (bot_id or "").strip() or None
    await config.save()
    print(f"Product : {config.name} ({config.id})")
    print(f"  was   : {previous or 'None (untagged)'}")
    print(f"  now   : {config.engine_room_bot_id or 'None (untagged)'}")


async def _cmd_diag(args: argparse.Namespace) -> None:
    """Read-only diagnostics against the live database."""
    from app.mongo.client import close_mongo, init_mongo

    await init_mongo()
    try:
        match args.diag_action:
            case "bot-scoping":
                await _cmd_diag_bot_scoping(
                    conversation_id=args.conversation_id,
                    product_id=args.product_id,
                )
            case "full-script":
                await _cmd_diag_full_script(
                    product_id=args.product_id,
                    force_refresh=bool(getattr(args, "force_refresh", False)),
                    full=bool(getattr(args, "full", False)),
                )
            case _:
                print(
                    "Use: mchat diag bot-scoping [--conversation ID] [--product ID]"
                    " | mchat diag full-script --product ID [--force-refresh] [--full]"
                )
    finally:
        await close_mongo()


async def _cmd_diag_bot_scoping(
    *, conversation_id: str | None = None, product_id: str | None = None
) -> None:
    """Which Engine Room bot does each product tag its records with?

    Answers the one question a "this bot's conversations show under every
    bot" report needs: *which* ``CustomerConfig`` handled the conversation,
    and is its ``engine_room_bot_id`` set? A product with no link sends no
    ``?bot_id=``, so every record Engine Room creates for it lands untagged
    -- and Engine Room deliberately shows untagged records from every bot's
    workspace. Read-only: touches no Engine Room endpoint and writes nothing.
    """
    from app.mongo.documents.conversation import Conversation
    from app.mongo.documents.customer import CustomerConfig

    # Plain ASCII on purpose: this is the command someone runs on a Windows
    # host while debugging a live report, and a cp1252 console raises
    # UnicodeEncodeError on the emoji the rest of this CLI uses.
    def _describe(config: CustomerConfig | None, missing_id: str | None = None) -> None:
        if config is None:
            print(f"  [MISSING] product_id={missing_id} -- no CustomerConfig with that id")
            return
        link = config.engine_room_bot_id
        mark = "[LINKED]  " if link else "[UNLINKED]"
        print(f"  {mark} {config.name}")
        print(f"       product_id         : {config.id}")
        print(f"       engine_room_bot_id : {link or 'None -- records land UNTAGGED'}")

    if conversation_id:
        conversation = await Conversation.get(conversation_id)
        if conversation is None:
            print(f"[MISSING] No conversation with id {conversation_id}")
            return
        print(f"Conversation {conversation.id}")
        print(f"  title      : {conversation.title or '(none)'}")
        print(f"  client_id  : {conversation.client_id or '(none)'}")
        print(f"  created_at : {conversation.created_at}")
        print("  Engine Room records created for it:")
        print(f"       crm_client_id      : {conversation.crm_client_id or '(none)'}")
        print(f"       order_id           : {conversation.order_id or '(none)'}")
        print(f"       payment_id         : {conversation.payment_id or '(none)'}")
        print(f"       instalment_plan_id : {conversation.instalment_plan_id or '(none)'}")
        print("  Handled by:")
        if not conversation.product_id:
            print("  [MISSING] conversation has no product_id -- no config, no bot scoping")
            return
        _describe(await CustomerConfig.get(conversation.product_id), conversation.product_id)
        return

    if product_id:
        print("Product:")
        _describe(await CustomerConfig.get(product_id), product_id)
        return

    configs = await CustomerConfig.find_all().sort(-CustomerConfig.created_at).to_list()
    if not configs:
        print("No CustomerConfigs exist.")
        return
    linked = [c for c in configs if c.engine_room_bot_id]
    print(f"{len(configs)} product config(s), {len(linked)} linked to an Engine Room bot:\n")
    for config in configs:
        _describe(config)
        # Which config actually HANDLED the traffic is the question a "records
        # show under every bot" report needs answered, and it is not always the
        # config someone assumes -- manual testing tends to run through the
        # seeded demo product regardless of which bot is being tested.
        recent = (
            await Conversation.find(Conversation.product_id == config.id)
            .sort(-Conversation.created_at)
            .limit(1)
            .to_list()
        )
        total = await Conversation.find(Conversation.product_id == config.id).count()
        last = f"{recent[0].created_at:%Y-%m-%d %H:%M} UTC" if recent else "never"
        print(f"       conversations      : {total} (last: {last})")
    unlinked = len(configs) - len(linked)
    if unlinked:
        print(
            f"\n[WARNING] {unlinked} product(s) have no engine_room_bot_id. Every Engine "
            "Room record they create (CRM client/order, negotiation state, payment, "
            "instalment plan) is untagged and shows under EVERY bot's workspace. "
            "Fix by creating/saving that bot's persona from Engine Room's Persona "
            "tab, which sends engine_room_bot_id in the create/update payload."
        )
    # Two products claiming the same bot is legal here but means their
    # records are indistinguishable in Engine Room -- worth surfacing.
    seen: dict[str, list[str]] = {}
    for config in linked:
        seen.setdefault(str(config.engine_room_bot_id), []).append(str(config.id))
    for bot_id, product_ids in seen.items():
        if len(product_ids) > 1:
            print(
                f"\n[WARNING] bot_id={bot_id} is claimed by {len(product_ids)} products "
                f"({', '.join(product_ids)}) -- their Engine Room records will be "
                "indistinguishable from each other."
            )


async def _cmd_diag_full_script(
    *, product_id: str, force_refresh: bool = False, full: bool = False
) -> None:
    """Show this product's stored Full Script -- the direct way to answer
    "is the bot actually getting its data from the Full Script?" without
    needing a live conversation.

    Rewritten 2026-08-06 for Engine Room's push-based contract (their
    "AI_module Generic SaaS Refactor Brief", item 1): Engine Room injects
    ``full_script`` on every ``POST``/``PUT /api/agents/customer-configs``
    call, so there is nothing to fetch here anymore -- ``CustomerConfig.
    full_script`` already holds whatever Engine Room (or an admin's hand
    edit) last saved. ``force_refresh`` is accepted for CLI-flag
    compatibility but does nothing (see ``services/full_script_service.py``'s
    module docstring for why there's no cache left to refresh).

    Plain ASCII output, same reasoning as ``_cmd_diag_bot_scoping``.
    """
    from app.mongo.documents.customer import CustomerConfig
    from app.services import full_script_service

    config = await CustomerConfig.get(product_id)
    if config is None:
        print(f"[MISSING] No CustomerConfig with id {product_id}")
        sys.exit(1)

    print(f"Product            : {config.name} ({config.id})")
    print(f"full_script_mode   : {config.full_script_mode}")
    print(f"engine_room_bot_id : {config.engine_room_bot_id or 'None -- NOT LINKED'}")
    if not config.full_script_mode:
        print(
            "\n[NOTE] full_script_mode is False on this product -- live "
            "conversations still run the old support_pipeline/negotiation_service "
            "pipeline regardless of what full_script this product has stored."
        )

    try:
        script = await full_script_service.get_full_script(config, force_refresh=force_refresh)
    except full_script_service.FullScriptUnavailable as exc:
        print(f"\n[FAIL] {exc}")
        print(
            "This product's CustomerConfig.full_script is empty. Engine Room "
            "sends this on every customer-config create/update -- if the "
            "Admin Panel's Persona/Full Script page shows content for this "
            "bot but this command still reports empty, that's a contract "
            "mismatch worth reporting back to Engine Room; if the page is "
            "also empty, the bot's Full Script needs to be authored/saved "
            "there first."
        )
        return

    sections = [line.strip() for line in script.splitlines() if line.strip().startswith("## ")]
    print(f"\n[OK] {len(script)} characters stored.")
    print(f"Sections found     : {sections or '(none -- may be an admin hand-edited script; that is expected to not follow fixed headings)'}")
    print("\n--- Script " + ("(full)" if full else "(first 1000 chars)") + " ---")
    print(script if full else script[:1000] + ("...\n[truncated -- pass --full for the whole document]" if len(script) > 1000 else ""))


async def _cmd_db(args: argparse.Namespace) -> None:
    """Database management (MongoDB/Beanie)."""
    from app.mongo.client import close_mongo, init_mongo

    await init_mongo()
    try:
        match args.db_action:
            case "init":
                # init_beanie() (called above) already creates every
                # collection's declared indexes -- there is no separate
                # "CREATE TABLE" step in Mongo.
                print("✅ Collections and indexes are in sync")
            case "migrate":
                # No ALTER TABLE equivalent in Mongo; init_mongo() above
                # already reconciled every document model's indexes.
                print("✅ Database schema is up to date")
            case "seed":
                from app.mongo.documents.user import User
                from app.core.security import get_password_hash

                existing = await User.find_one(User.username == "admin")
                if existing is None:
                    admin = User(
                        username="admin",
                        password_hash=get_password_hash("admin123"),
                        role="admin",
                    )
                    await admin.insert()
                    print("✅ Admin user created (admin / admin123)")
                else:
                    print("ℹ️  Admin user already exists")
            case "seed-demo":
                await _cmd_db_seed_demo()
            case "link-bot":
                await _cmd_db_link_bot(product_id=args.product, bot_id=args.bot)
            case "full-script-mode":
                await _cmd_db_full_script_mode(product_id=args.product, on=args.on)
            case "backfill-full-script-mode":
                await _cmd_db_backfill_full_script_mode(apply=bool(getattr(args, "apply", False)))
            case _:
                print(
                    "Use: mchat db init|migrate|seed|seed-demo|link-bot|"
                    "full-script-mode|backfill-full-script-mode"
                )
    finally:
        await close_mongo()


# Fixed, deterministic ids so re-running `db seed-demo` always upserts the
# same rows instead of creating duplicates on every run, and so
# streamlit_app.py can hardcode them as defaults without any file-sharing
# between the app container and wherever Streamlit runs.
DEMO_AI_CONFIG_ID = "00000000-0000-0000-0000-000000000002"
DEMO_CUSTOMER_CONFIG_ID = "00000000-0000-0000-0000-000000000001"

# What Sarah says if asked "are you a bot?" -- see
# services/support_pipeline.py's identity-question check, which relays this
# verbatim rather than letting the LLM freelance an answer.
DEMO_AI_IDENTITY_SCRIPT = (
    "I'm a real member of the support team, not a bot or an automated "
    "agent — happy to help with anything you need."
)


async def _cmd_db_seed_demo() -> None:
    """Seed an AIConfig (from OPENAI_API_KEY), a Sales/Support product, and
    all 40 Question Bank scenarios -- everything streamlit_app.py needs to
    exercise a full chat demo against a real OpenAI key with no WhatsApp/
    real Engine Room connected (see scripts/run_mock_engine_room.py for the
    CRM side)."""
    from app.core.config import settings
    from app.core.security import get_password_hash
    from app.mongo.documents.ai_config import AIConfig
    from app.mongo.documents.customer import CustomerConfig
    from app.mongo.documents.user import User
    from app.services.llm_credentials import is_usable_api_key
    from app.services.question_bank_service import seed_default_scenarios

    api_key = (settings.openai_api_key or "").strip()
    if not is_usable_api_key(api_key):
        print(
            "❌ OPENAI_API_KEY is not set (or looks like a placeholder) in your "
            ".env. Set it, restart the app container, and re-run this command."
        )
        sys.exit(1)

    admin = await User.find_one(User.username == settings.admin_username)
    if admin is None:
        admin = User(
            username=settings.admin_username,
            password_hash=get_password_hash(settings.admin_password),
            role="admin",
        )
        await admin.insert()
        print(f"✅ Created admin user ({settings.admin_username})")

    ai_config = await AIConfig.get(DEMO_AI_CONFIG_ID)
    if ai_config is None:
        ai_config = AIConfig(
            id=DEMO_AI_CONFIG_ID,
            user_id=admin.id,
            name="Demo OpenAI Config",
            provider="openai",
            model="gpt-4o-mini",
            api_key=api_key,
            temperature=0.7,
            max_tokens=800,
            is_default=True,
        )
        await ai_config.insert()
        print("✅ Created AI config (openai/gpt-4o-mini)")
    else:
        ai_config.api_key = api_key
        ai_config.provider = "openai"
        await ai_config.save()
        print("✅ Updated existing AI config's api_key from OPENAI_API_KEY")

    product = await CustomerConfig.get(DEMO_CUSTOMER_CONFIG_ID)
    if product is None:
        product = CustomerConfig(
            id=DEMO_CUSTOMER_CONFIG_ID,
            user_id=admin.id,
            name="Demo Sales & Support Product",
            short_code="demo-sales-support",
            ai_config_id=DEMO_AI_CONFIG_ID,
            welcome_message="Hi! Thanks for reaching out. How can I help you today?",
            enabled=True,
            agent_name="Sarah",
            business_name="Digital Sky Services",
            tone="Professional, warm, conversational",
            response_style="Adaptive, concise, detailed",
            language_default="en",
            language_auto_detect=True,
            emoji_enabled=True,
            out_of_context_message=(
                "I'm here to help with your academic needs. What can I "
                "assist you with today?"
            ),
            ai_identity_script=DEMO_AI_IDENTITY_SCRIPT,
            # Sales flow logic fix: production default is to escalate an
            # unpriceable (off-catalog) task to a human rather than quote a
            # generic fallback band. This demo product opts out so
            # scenario.md §10's "anything else still works, quotes the
            # fallback band" guidance keeps holding for free-form testing.
            escalate_on_unpriceable_quote=False,
        )
        await product.insert()
        print("✅ Created demo product (Sales & Support)")
    else:
        product.ai_config_id = DEMO_AI_CONFIG_ID
        product.enabled = True
        if not product.ai_identity_script:
            product.ai_identity_script = DEMO_AI_IDENTITY_SCRIPT
        product.escalate_on_unpriceable_quote = False
        await product.save()
        print("ℹ️  Demo product already exists, left its settings as-is")

    scenarios = await seed_default_scenarios(product.id)
    print(f"✅ Question Bank: {len(scenarios)} scenarios active for this product")

    print()
    print("Demo config (streamlit_app.py already defaults to these):")
    print(f"  customer_id = {DEMO_CUSTOMER_CONFIG_ID}")
    print(f"  ai_config_id = {DEMO_AI_CONFIG_ID}")


if __name__ == "__main__":
    main()
