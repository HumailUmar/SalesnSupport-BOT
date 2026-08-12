"""Pre-defined bot response templates per question-bank scenario, with placeholders replaced by CRM data at runtime."""

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class QuestionBankTemplate(MongoBaseDocument):
    """Pre-defined bot response template for a question-bank scenario, with CRM-data placeholders."""

    scenario_code: Indexed(str, unique=True)  # type: ignore[valid-type]
    scenario_name: str
    scenario_category: str
    response_template: str
    action_type: str
    requires_crm_data: bool = False
    context_note: str | None = None
    is_active: bool = True

    class Settings:
        name = "question_bank_templates"
        indexes = [
            IndexModel(["scenario_code", "is_active"], name="ix_qb_template_scenario_active"),
            IndexModel(["scenario_category"], name="ix_qb_template_category"),
        ]
