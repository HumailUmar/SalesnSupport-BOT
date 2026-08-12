"""Test Scenario Model — reusable test scenario configurations for distributed load testing."""

import random
import re
import uuid
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TestScenario(MongoBaseDocument):
    """Reusable test scenario configuration — named scenario with prompts and weight for load testing."""

    load_test_id: str
    name: str
    description: str | None = None
    weight: int = 1
    prompts: list[Any] = Field(default_factory=list)
    think_time_config: dict[str, Any] | None = None
    variables: dict[str, Any] | None = None
    request_overrides: dict[str, Any] | None = None
    display_order: int = 0

    class Settings:
        name = "test_scenarios"
        indexes = [
            IndexModel(["load_test_id", "display_order"], name="ix_test_scenarios_load_test_order"),
        ]

    def render_prompt(self, prompt_index: int = 0) -> dict[str, Any]:
        """Render a prompt with variable substitution."""
        if not self.prompts or prompt_index >= len(self.prompts):
            return {"role": "user", "content": "Hello"}

        prompt = self.prompts[prompt_index].copy()

        if not prompt.get("is_template", False):
            return prompt

        content = prompt["content"]
        variables = self.variables or {}

        def replace_var(match: re.Match) -> str:
            var_name = match.group(1)
            if var_name not in variables:
                return match.group(0)

            var_config = variables[var_name]
            var_type = var_config.get("type", "list")

            if var_type == "list":
                values = var_config.get("values", [])
                return random.choice(values) if values else ""
            elif var_type == "random_int":
                min_val = var_config.get("min", 0)
                max_val = var_config.get("max", 100)
                return str(random.randint(min_val, max_val))
            elif var_type == "random_float":
                min_val = var_config.get("min", 0.0)
                max_val = var_config.get("max", 1.0)
                return f"{random.uniform(min_val, max_val):.2f}"
            elif var_type == "uuid":
                return str(uuid.uuid4())
            else:
                return match.group(0)

        rendered_content = re.sub(r"\{\{(\w+)\}\}", replace_var, content)

        return {"role": prompt.get("role", "user"), "content": rendered_content}

    def get_think_time_ms(self) -> int:
        """Get think time in milliseconds based on configuration."""
        config = self.think_time_config or {}
        min_ms = config.get("min_ms", 1000)
        max_ms = config.get("max_ms", 3000)
        distribution = config.get("distribution", "uniform")

        if distribution == "constant":
            return min_ms
        elif distribution == "exponential":
            mean = (min_ms + max_ms) / 2
            value = random.expovariate(1 / mean)
            return int(max(min_ms, min(max_ms, value)))
        else:
            return random.randint(min_ms, max_ms)
