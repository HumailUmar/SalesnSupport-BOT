"""Email Template model — reusable email template assignable to an agent."""

from enum import Enum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class EmailTemplateType(str, Enum):
    """Type of email template."""

    BUILTIN = "BUILTIN"
    CUSTOM_HTML = "CUSTOM_HTML"
    SENDGRID = "SENDGRID"
    MAILCHIMP = "MAILCHIMP"
    BREVO = "BREVO"

class EmailTemplate(MongoBaseDocument):
    """Reusable email template (built-in, custom HTML, or third-party provider) assignable to an agent."""

    tenant_id: str
    name: str
    description: str | None = None
    template_type: EmailTemplateType = EmailTemplateType.BUILTIN
    builtin_name: str | None = None
    html_content: str | None = None
    external_provider: str | None = None
    external_template_id: str | None = None
    external_config: dict[str, Any] | None = None
    preview_html: str | None = None
    is_active: bool = True

    class Settings:
        name = "email_templates"
