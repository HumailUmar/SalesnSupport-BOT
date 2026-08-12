"""Application configuration using pydantic-settings."""

from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # MongoDB Atlas — see app/mongo/. Never hardcode a real URI here or in
    # .env.example; only in a local .env.
    mongodb_uri: str | None = None
    mongodb_database: str = "sales_bot"
    mongodb_min_pool_size: int = 0
    mongodb_max_pool_size: int = 100
    mongodb_server_selection_timeout_ms: int = 10000
    # Atlas Vector Search index over `document_chunks.embedding` (TRD §4.5
    # file reading). Empty = no index, and retrieval falls back to exact
    # cosine computed in process -- correct and instant for a per-conversation
    # scope, and it needs no Atlas index to exist. Set this only once the
    # index is actually created, or every search errors and falls back anyway.
    mongodb_vector_index: str = ""

    # JWT
    jwt_secret: str = "change-this-to-a-random-secret-key"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440

    # Milvus
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    milvus_enabled: bool = False

    # Embedding global defaults (admin UI → DB overrides these at runtime; .env is fallback only)
    #
    # OpenAI, not Ollama: this deployment has a real OpenAI key and no Ollama
    # host, so the old default meant every embedding call went to
    # localhost:11434, failed, and `EmbeddingService._embed` degraded to a
    # zero vector -- which retrieves nothing while looking like it worked.
    # `embedding_api_base` MUST stay empty for `openai`: it is passed straight
    # through as the SDK's `base_url`, so any value here points the OpenAI
    # client somewhere that is not OpenAI.
    embedding_provider: str = "openai"
    embedding_model: str = "text-embedding-3-small"
    embedding_api_base: str = ""
    embedding_dimension: int = 1536
    embedding_model_max_mb: int = 2048

    # Maintenance & server ops (persisted in settings DB; synced at startup)
    maintenance_mode: bool = False
    server_ops_skills_enabled: bool = False
    server_ops_skill_allowlist: list[str] | None = None
    server_ops_shell_allowlist: list[dict] | None = None

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Cloud portal: SMS OTP (dev: fixed code when sms_dev_mode=true)
    sms_dev_mode: bool = False
    sms_dev_code: str = "123456"
    otp_expire_seconds: int = 600
    otp_send_cooldown_seconds: int = 60
    # Aliyun SMS (same template as www.9235.net — patentapi UserService)
    aliyun_sms_access_key_id: str = ""
    aliyun_sms_access_key_secret: str = ""
    aliyun_sms_sign_name: str = "笑溢网络"
    aliyun_sms_template_code: str = "SMS_289525897"
    aliyun_sms_alert_template_code: str = ""
    aliyun_sms_region: str = "cn-hangzhou"

    # Notification (runtime synced from settings DB; default dev=log only)
    sms_default_provider: str = "dev"
    sms_phone_allowlist: list[str] | None = None
    sms_alert_phones: list[str] | None = None
    sms_send_cooldown_seconds: int = 60
    sms_workflow_alert_enabled: bool = False
    notification_skills_enabled: bool = False
    notification_skill_allowlist: list[str] | None = None

    # Engine Room (Module 2) — CRM bridge, now pointed at the real backend
    # (backend/, FastAPI + Mongo, /api/v1/engine-room/*) instead of the mock
    # server (tests/mocks/engine_room.py, still used by the pytest suite only).
    engine_room_base_url: str = "http://localhost:8000"
    # Shared secret this module checks on INBOUND calls FROM the backend
    # (POST /api/bot/mode/force-support, /api/bot/payment/confirmed) — must
    # match the backend's own AI_MODULE_API_KEY setting. Unrelated to the
    # OUTBOUND auth below (that's a real per-request JWT, not a static key).
    engine_room_api_key: str = ""
    engine_room_timeout_seconds: float = 8.0
    # OUTBOUND auth: the backend's Engine Room endpoints are JWT-only (no
    # static API-key path) — this module logs in once with a seeded service
    # account (backend/seed_ai_module_service_account.py) and caches/refreshes
    # the token (see CrmClient._get_access_token). engine_room_tenant_id is
    # that service account's one Tenant (printed by the seed script) — every
    # Engine Room request body's `tenant_id` field is set to this value, since
    # the backend also expects it in the body on top of deriving it from the JWT.
    engine_room_service_email: str = ""
    engine_room_service_password: str = ""
    engine_room_tenant_id: str = ""

    # WhatsApp Cloud API (optional env fallback — a Channel row's own `config`
    # JSON always wins when set; these only fill in what a channel doesn't
    # already carry, so a single-tenant deployment can run off .env alone
    # instead of an admin-panel Channel setup step).
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""

    # Patent portal / SSO (optional; set in .env for your deployment)
    patent9235_base_url: str = ""
    patent_portal_url_template: str = ""
    patent9235_jwt_secret: str = ""
    patent9235_sso_product_id: str = "pdmchat"
    patent9235_sso_channel_id: str = "mchat01"
    patent9235_sso_login_url: str = ""

    # Encrypt skill_bindings secrets at rest (Fernet key or any string — hashed if needed)
    secrets_encryption_key: str = ""

    # Invoice header (portal order PDF/HTML)
    invoice_company_name: str = "MChat Cloud"
    invoice_company_tax_id: str = ""
    invoice_support_email: str = ""

    # Public site URL (checkout callbacks, invoices)
    mchat_public_base_url: str = ""
    alipay_app_id: str = ""
    alipay_private_key: str = ""
    alipay_public_key: str = ""
    alipay_notify_path: str = "/api/pay/alipay/notify"
    wechat_pay_app_id: str = "wx72863a0d11e809e0"
    wechat_pay_mch_id: str = "1679561189"
    wechat_pay_api_key: str = ""
    wechat_pay_notify_path: str = "/api/pay/wechat/notify"

    # WeChat JS-SDK for H5 wx-open-launch-weapp (fallback: first enabled wechat channel)
    wechat_jssdk_app_id: str = ""
    wechat_jssdk_app_secret: str = ""

    # Mini program URL Link generation (target shop MP, e.g. wheelchair advisor)
    miniprogram_jump_app_id: str = ""
    miniprogram_jump_app_secret: str = ""

    # Default admin (created on first startup if missing)
    admin_username: str = "admin"
    admin_password: str = "admin123"
    show_bootstrap_credentials: bool = True

    # CORS
    cors_origins: str = "*"

    # Server
    server_host: str = "0.0.0.0"
    server_port: int = 3001
    # development | production — production enforces secure defaults at startup
    environment: str = "development"
    # TRD Platform Standard #11 "HTTPS Only" — off by default so local/Docker
    # dev (plain HTTP) keeps working; a production deployment terminating
    # HTTPS at a reverse proxy should leave this off too (the proxy already
    # only forwards HTTPS traffic). Set true only when this process itself
    # is the TLS termination point and should redirect any stray HTTP request.
    force_https: bool = False

    # Background worker (independent process)
    worker_enabled: bool = False
    worker_timezone: str = "Asia/Shanghai"
    worker_log_cleanup_enabled: bool = True
    worker_log_retention_days: int = 14
    worker_usage_reset_enabled: bool = True
    # `I10`: run the mutual-silence hand-over release clock (DSS Script
    # S8 / BRD F10). On by default -- an escalation nobody releases
    # leaves the client in permanent, invisible silence.
    worker_escalation_release_enabled: bool = True

    # Rate limiting
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 60
    rate_limit_period: int = 60
    login_rate_limit: int = 5
    login_rate_limit_period: int = 60
    # The widget UI polls conversation/message lists frequently while a chat
    # is open (several GETs per render, on top of each chat POST), and every
    # host-machine request shares ONE rate-limit key when proxied through a
    # single gateway IP (e.g. Docker's bridge) -- the shared 60/60s default
    # was measured live exhausting itself mid-conversation and 429ing real
    # widget traffic (including the chat endpoint itself), not just abuse.
    # A higher, dedicated budget for the widget's own paths leaves the
    # tighter global default doing its job everywhere else.
    widget_rate_limit: int = 300
    widget_rate_limit_period: int = 60

    # Skills — platform dir + optional external packs (e.g. separate patent repo)
    skills_dir: str = "../../skills"
    # Comma/colon-separated extra roots scanned after SKILLS_DIR (absolute path recommended)
    extra_skills_dirs: str = ""
    # Patent workflow showcase (templates/presets reference these skill names; not bundled in mchat)
    patent_workflow_showcase_enabled: bool = True
    patent_workflow_search_skill: str = "patent-search"
    patent_workflow_report_skill: str = "patent-report"
    # Optional note for ops/docs (e.g. /path/to/skills/patents)
    patent_skills_source: str = ""

    # Tenant workspace (Plan A local volume + Plan B container sidecar)
    workspace_root_dir: str = "../../data/tenants"
    workspace_default_mode: str = "local"  # local | container
    workspace_container_enabled: bool = False
    workspace_container_image: str = "python:3.12-slim"
    workspace_container_python: str = "python3"
    workspace_container_name_prefix: str = "mchat-ws"
    workspace_container_label: str = "mchat.workspace"
    # Sidecar hardening (Phase 1): empty network = default bridge; use "none" to isolate
    workspace_container_network: str = ""
    workspace_container_pids_limit: int = 256
    workspace_container_memory: str = ""  # e.g. 512m
    workspace_container_cpus: str = ""  # e.g. 1.0
    # Sidecar idle recycle (worker); 0 = disabled
    workspace_sidecar_idle_minutes: int = 120
    workspace_sidecar_recycle_enabled: bool = False
    # Optional legacy Cloud studio root ({root}/{user_id}/{channel_id}); empty = unified layout
    workspace_legacy_studio_dir: str = ""

    # File uploads
    # Inside the repo, NOT a Docker named volume: uploads used to land in
    # `mchat_uploads`, whose only real location is inside the Docker VM
    # (`/var/lib/docker/volumes/...`) -- unreachable from Explorer on Windows,
    # so a client's uploaded brief could only be looked at through
    # `docker compose cp`. `app/` is already bind-mounted into the container
    # (`./app:/srv/app/app`), so this path is the same directory on both
    # sides. `.gitignore`'s `uploads/` rule already covers it at any depth.
    upload_dir: str = "./app/uploads"
    max_upload_size_mb: int = 50
    storage_backend: str = "local"  # local | s3 | minio
    s3_endpoint: str = ""
    s3_region: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "mchat-uploads"
    s3_use_ssl: bool = False
    s3_public_base_url: str = ""
    s3_force_path_style: bool = True
    # Require ?exp=&sig= on GET /uploads (legacy tokenless URLs still work when false)
    uploads_require_signed_access: bool = False
    uploads_signed_url_ttl_seconds: int = 60 * 60 * 24 * 365

    # LLM provider API keys (optional env fallback when a product's AI Config
    # doesn't have its own key set). 4 documented/supported providers: OpenAI,
    # Anthropic (Claude), Google (Gemini), Groq. Other OpenAI-compatible
    # endpoints (Ollama, DeepSeek, etc.) remain selectable per AI Config with
    # their own api_key/api_base — they just don't get a blanket .env fallback.
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    google_api_key: str = ""
    groq_api_key: str = ""

    # Embedding API key (falls back to openai_api_key)
    embedding_api_key: str = ""

    # Reranker (global defaults; per KB can override)
    rerank_provider: str = "lexical"  # none, lexical, cohere, bge, cross-encoder
    rerank_model: str = ""
    cohere_api_key: str = ""

    # Speech-to-text (STT)
    stt_enabled: bool = True
    # openai = Whisper API; local = faster-whisper (optional pip install)
    stt_provider: str = "openai"
    stt_openai_api_key: str = ""
    stt_model: str = "whisper-1"
    stt_language: str = "zh"
    stt_max_audio_mb: int = 10
    # local faster-whisper model size: tiny, base, small, medium, large-v3
    stt_local_model: str = "base"

    @property
    def upload_path(self) -> Path:
        from app.utils.upload_paths import resolve_upload_root

        return resolve_upload_root(self.upload_dir)

    @property
    def skills_path(self) -> Path:
        from app.core.skills_paths import resolve_skills_root

        return resolve_skills_root(self.skills_dir)


settings = Settings()
