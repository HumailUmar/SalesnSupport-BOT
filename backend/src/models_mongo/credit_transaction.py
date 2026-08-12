"""CreditTransaction model — audit-trail record of every credit addition/deduction."""

from enum import Enum

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TransactionType(str, Enum):
    """Credit transaction types."""

    PURCHASE = "PURCHASE"
    SUBSCRIPTION_ALLOCATION = "SUBSCRIPTION_ALLOCATION"
    USAGE = "USAGE"
    REFUND = "REFUND"
    ADJUSTMENT = "ADJUSTMENT"
    AGENT_REVENUE = "AGENT_REVENUE"

class ActionType(str, Enum):
    """Action types for credit deduction (application-level cost lookup, not a DB column type)."""

    CHAT_MESSAGE = "CHAT_MESSAGE"
    AGENT_EXECUTION = "AGENT_EXECUTION"
    TOOL_USE = "TOOL_USE"
    FILE_UPLOAD = "FILE_UPLOAD"
    KNOWLEDGE_BASE_QUERY = "KNOWLEDGE_BASE_QUERY"
    CHAT_MESSAGE_GPT4 = "CHAT_MESSAGE_GPT4"
    CHAT_MESSAGE_GPT35 = "CHAT_MESSAGE_GPT35"
    CHAT_MESSAGE_CLAUDE = "CHAT_MESSAGE_CLAUDE"
    CHAT_MESSAGE_GEMINI = "CHAT_MESSAGE_GEMINI"

    @staticmethod
    def get_credit_cost(action_type: "ActionType") -> int:
        """Get credit cost for an action type (BYOK model: 1 credit per action, uploads cost 2)."""
        costs = {
            ActionType.CHAT_MESSAGE: 1,
            ActionType.AGENT_EXECUTION: 1,
            ActionType.TOOL_USE: 1,
            ActionType.FILE_UPLOAD: 2,
            ActionType.KNOWLEDGE_BASE_QUERY: 1,
            ActionType.CHAT_MESSAGE_GPT4: 1,
            ActionType.CHAT_MESSAGE_GPT35: 1,
            ActionType.CHAT_MESSAGE_CLAUDE: 1,
            ActionType.CHAT_MESSAGE_GEMINI: 1,
        }
        return costs.get(action_type, 1)

class CreditTransaction(MongoBaseDocument):
    """Audit-trail record of every credit addition/deduction."""

    credit_balance_id: Indexed(str)  # type: ignore[valid-type]
    tenant_id: Indexed(str)  # type: ignore[valid-type]
    transaction_type: TransactionType
    amount: int
    balance_after: int
    description: str | None = None
    reference_id: Indexed(str) | None = None  # type: ignore[valid-type]
    reference_type: str | None = None
    transaction_metadata: str | None = None
    idempotency_key: str | None = None

    class Settings:
        name = "credit_transactions"
        indexes = [
            IndexModel(["transaction_type"], name="ix_credit_transactions_type"),
            IndexModel(
                ["idempotency_key"], name="ix_credit_transactions_idempotency_key", unique=True, sparse=True
            ),
        ]

    @property
    def is_credit(self) -> bool:
        """Check if transaction adds credits."""
        return self.amount > 0

    @property
    def is_debit(self) -> bool:
        """Check if transaction deducts credits."""
        return self.amount < 0
