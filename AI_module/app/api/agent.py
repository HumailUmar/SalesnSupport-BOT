"""Agent management API router."""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.middleware.auth import require_permission, Permission
from app.mongo.documents.user import User
from app.schemas.agent import (
    AIConfigCreate,
    AIConfigResponse,
    AIConfigUpdate,
    ConnectionTestRequest,
    ConnectionTestResponse,
    CustomerConfigCreate,
    CustomerConfigResponse,
    ModelCatalogRequest,
    ModelCatalogResponse,
    QuestionBankReseedResponse,
    QuestionBankScenarioCreate,
    QuestionBankScenarioResponse,
    QuestionBankScenarioUpdate,
    UploadedAssetResponse,
)
from app.services import question_bank_service
from app.services.agent_service import AgentService
from app.services.model_catalog import ConnectionParams, list_models, test_connection
from app.utils.chat_upload import save_chat_attachment

router = APIRouter()


async def _owned_customer_config(config_id: str, admin: User):
    """Ownership check shared by every question-bank route below -- a
    product's Question Bank is a sub-resource of its CustomerConfig, so it
    gets the exact same admin-scoping (`AgentService.get_customer_config`
    already filters by `user_id`) rather than a parallel check."""
    service = AgentService()
    config = await service.get_customer_config(config_id=config_id, user_id=admin.id)
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer config not found")
    return config


@router.post("/ai-configs", response_model=AIConfigResponse, status_code=status.HTTP_201_CREATED)
async def create_ai_config(
    request: AIConfigCreate,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Create a new AI configuration."""
    service = AgentService()
    return await service.create_ai_config(user_id=admin.id, data=request)


@router.get("/ai-configs", response_model=list[AIConfigResponse])
async def list_ai_configs(
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """List all AI configurations for current user."""
    service = AgentService()
    return await service.list_ai_configs(user_id=admin.id)


@router.get("/ai-configs/{config_id}", response_model=AIConfigResponse)
async def get_ai_config(
    config_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Get a specific AI configuration."""
    service = AgentService()
    config = await service.get_ai_config(
        config_id=config_id, user_id=admin.id
    )
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI config not found",
        )
    return config


@router.put("/ai-configs/{config_id}", response_model=AIConfigResponse)
async def update_ai_config(
    config_id: str,
    request: AIConfigUpdate,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Update an AI configuration."""
    service = AgentService()
    config = await service.update_ai_config(
        config_id=config_id, user_id=admin.id, data=request
    )
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI config not found",
        )
    return config


@router.post("/ai-configs/models", response_model=ModelCatalogResponse)
async def fetch_model_catalog(
    request: ModelCatalogRequest,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """List models from provider API (OpenAI-compatible, Anthropic, Google)."""
    api_key = request.api_key
    if not api_key.strip() and request.config_id:
        service = AgentService()
        cfg = await service.get_ai_config(request.config_id, admin.id)
        if cfg:
            api_key = cfg.api_key
    models = await list_models(
        ConnectionParams(
            provider=request.provider,
            api_key=api_key,
            api_base=request.api_base,
        )
    )
    return ModelCatalogResponse(models=models)


@router.post("/ai-configs/test", response_model=ConnectionTestResponse)
async def test_ai_connection(
    request: ConnectionTestRequest,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Send a minimal chat request to verify API credentials."""
    api_key = request.api_key
    api_base = request.api_base
    if request.config_id:
        service = AgentService()
        cfg = await service.get_ai_config(request.config_id, admin.id)
        if cfg is None:
            raise HTTPException(status_code=404, detail="AI config not found")
        if not api_key.strip():
            api_key = cfg.api_key
        if api_base is None:
            api_base = cfg.api_base
    ok, message = await test_connection(
        ConnectionParams(
            provider=request.provider,
            api_key=api_key,
            api_base=api_base,
        ),
        model=request.model,
    )
    return ConnectionTestResponse(ok=ok, message=message)


@router.delete("/ai-configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_ai_config(
    config_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Delete an AI configuration."""
    service = AgentService()
    success = await service.delete_ai_config(
        config_id=config_id, user_id=admin.id
    )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI config not found",
        )
    return None


@router.post("/customer-configs", response_model=CustomerConfigResponse, status_code=status.HTTP_201_CREATED)
async def create_customer_config(
    request: CustomerConfigCreate,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Create a new customer service configuration."""
    service = AgentService()
    return await service.create_customer_config(
        user_id=admin.id, data=request
    )


@router.get("/customer-configs", response_model=list[CustomerConfigResponse])
async def list_customer_configs(
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """List all customer configurations for current user."""
    service = AgentService()
    return await service.list_customer_configs(user_id=admin.id)


@router.put("/customer-configs/{config_id}", response_model=CustomerConfigResponse)
async def update_customer_config(
    config_id: str,
    request: CustomerConfigCreate,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Update a customer configuration."""
    service = AgentService()
    config = await service.update_customer_config(
        config_id=config_id, user_id=admin.id, data=request
    )
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer config not found",
        )
    return config


@router.get("/customer-configs/{config_id}", response_model=CustomerConfigResponse)
async def get_customer_config(
    config_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Get a specific customer configuration."""
    service = AgentService()
    config = await service.get_customer_config(
        config_id=config_id, user_id=admin.id
    )
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer config not found",
        )
    return config


@router.delete("/customer-configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_customer_config(
    config_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Delete a customer (product) configuration."""
    service = AgentService()
    success = await service.delete_customer_config(
        config_id=config_id, user_id=admin.id
    )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer config not found",
        )
    return None


@router.post(
    "/customer-configs/upload-asset",
    response_model=UploadedAssetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_customer_config_asset(
    file: UploadFile = File(...),
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Upload an asset that can be attached by customer-config auto replies."""
    del admin
    attachment = await save_chat_attachment(file)
    mime = str(attachment.get("mime") or "")
    asset_type = "video" if mime.startswith("video/") else "image" if mime.startswith("image/") else "file"
    return UploadedAssetResponse(
        url=str(attachment["url"]),
        name=str(attachment["name"]),
        mime=mime,
        size=int(attachment.get("size") or 0),
        type=asset_type,
    )


# ─── Question Bank scenarios (ARCHITECTURE.md §7.2 / TRD §4.8.2, §4.8.4
# step 6: "Team adds new scenario to question bank via Admin Panel") ───────
# Scoped under a product's own customer-config id, same ownership model as
# every other product sub-resource in this router.


@router.get(
    "/customer-configs/{config_id}/question-bank",
    response_model=list[QuestionBankScenarioResponse],
)
async def list_question_bank_scenarios(
    config_id: str,
    active_only: bool = False,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """List this product's Question Bank scenarios (Admin Panel's scenario
    table view). ``active_only=true`` filters out disabled scenarios --
    default is everything, since an admin editing the catalog needs to see
    inactive rows too, unlike the bot's own runtime matching
    (``question_bank_service.match_scenario``), which always filters."""
    await _owned_customer_config(config_id, admin)
    scenarios = await question_bank_service.load_scenarios(config_id, active_only=active_only)
    return [QuestionBankScenarioResponse.model_validate(s) for s in scenarios]


@router.post(
    "/customer-configs/{config_id}/question-bank",
    response_model=QuestionBankScenarioResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_question_bank_scenario(
    config_id: str,
    request: QuestionBankScenarioCreate,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Add a new scenario -- the Admin Panel action the TRD's own §4.8.4
    unanswered-question flow ends on (step 6)."""
    await _owned_customer_config(config_id, admin)
    try:
        scenario = await question_bank_service.create_scenario(
            config_id,
            scenario_number=request.scenario_number,
            category=request.category,
            trigger_description=request.trigger_description,
            bot_response=request.bot_response,
            action_type=request.action_type,
            order_id_required=request.order_id_required,
            confidence_threshold_override=request.confidence_threshold_override,
            sort_order=request.sort_order,
            active=request.active,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)) from e
    return QuestionBankScenarioResponse.model_validate(scenario)


@router.get(
    "/customer-configs/{config_id}/question-bank/{scenario_id}",
    response_model=QuestionBankScenarioResponse,
)
async def get_question_bank_scenario(
    config_id: str,
    scenario_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    await _owned_customer_config(config_id, admin)
    scenario = await question_bank_service.get_scenario(config_id, scenario_id)
    if scenario is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    return QuestionBankScenarioResponse.model_validate(scenario)


@router.patch(
    "/customer-configs/{config_id}/question-bank/{scenario_id}",
    response_model=QuestionBankScenarioResponse,
)
async def update_question_bank_scenario(
    config_id: str,
    scenario_id: str,
    request: QuestionBankScenarioUpdate,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Edit an existing scenario's trigger/response/routing -- e.g. the bot
    keeps mis-escalating a paraphrase, so an admin tightens
    ``trigger_description`` or lowers ``confidence_threshold_override``."""
    await _owned_customer_config(config_id, admin)
    updates = request.model_dump(exclude_unset=True)
    try:
        scenario = await question_bank_service.update_scenario(config_id, scenario_id, updates=updates)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)) from e
    if scenario is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    return QuestionBankScenarioResponse.model_validate(scenario)


@router.delete(
    "/customer-configs/{config_id}/question-bank/{scenario_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_question_bank_scenario(
    config_id: str,
    scenario_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    await _owned_customer_config(config_id, admin)
    deleted = await question_bank_service.delete_scenario(config_id, scenario_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    return None


@router.post(
    "/customer-configs/{config_id}/question-bank/reseed-defaults",
    response_model=QuestionBankReseedResponse,
)
async def reseed_question_bank_defaults(
    config_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Reload the 40 Question_Bank_v2.pdf default scenarios for this
    product. Idempotent (``question_bank_service.seed_default_scenarios``'s
    own contract) unless the product already has rows -- a fresh product
    created via the Admin Panel has none yet, so this is how "create bot on
    Admin Panel" gets its starting Question Bank without a human
    hand-typing all 40 scenarios first."""
    await _owned_customer_config(config_id, admin)
    scenarios = await question_bank_service.seed_default_scenarios(config_id)
    return QuestionBankReseedResponse(scenario_count=len(scenarios))


@router.post(
    "/customer-configs/{config_id}/question-bank/seed-generic-starter",
    response_model=QuestionBankReseedResponse,
)
async def seed_question_bank_generic_starter(
    config_id: str,
    admin: User = Depends(require_permission(Permission.AGENTS_WRITE)),
):
    """Load a small, industry-neutral starter Question Bank (order status,
    cancellation/refund, human handoff, payment issue, complaint, business
    info, new enquiry) instead of the 40 scenarios written for the academic
    writing business. The alternative one-click starting point for any
    other kind of tenant -- a car dealership, a clinic, anyone else --
    same idempotent contract as ``reseed-defaults`` above (no-op if the
    product already has scenario rows)."""
    await _owned_customer_config(config_id, admin)
    scenarios = await question_bank_service.seed_generic_starter_scenarios(config_id)
    return QuestionBankReseedResponse(scenario_count=len(scenarios))
