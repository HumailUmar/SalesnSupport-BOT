"""External monitoring platform connection config for exporting load test metrics (DataDog, Grafana, etc.)."""

import json
from datetime import datetime
from enum import Enum
from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class MonitoringProvider(str, Enum):
    """Supported monitoring platforms."""

    DATADOG = "datadog"
    OPENTELEMETRY = "opentelemetry"
    GRAFANA_CLOUD = "grafana_cloud"
    PROMETHEUS = "prometheus"
    WEBHOOK = "webhook"
    SLACK = "slack"
    PAGERDUTY = "pagerduty"

class MonitoringIntegration(MongoBaseDocument):
    """External monitoring platform connection config for exporting load test metrics."""

    tenant_id: str
    name: str
    provider: MonitoringProvider
    config_data_encrypted: str | None = None
    is_active: bool = True
    export_settings: dict[str, Any] | None = None
    last_sync_at: datetime | None = None
    sync_status: str | None = None
    sync_error: str | None = None

    class Settings:
        name = "monitoring_integrations"
        indexes = [
            IndexModel(["tenant_id", "is_active"], name="ix_monitoring_integrations_tenant_active"),
            IndexModel(["tenant_id", "provider"], name="ix_monitoring_integrations_tenant_provider"),
        ]

    def set_config(self, config: dict) -> None:
        """Encrypt and store provider configuration."""
        from src.services.agents.security import encrypt_value

        self.config_data_encrypted = encrypt_value(json.dumps(config))

    def get_config(self) -> dict:
        """Decrypt and return provider configuration."""
        if not self.config_data_encrypted:
            return {}

        from src.services.agents.security import decrypt_value

        return json.loads(decrypt_value(self.config_data_encrypted))

    @staticmethod
    def get_config_schema(provider: "MonitoringProvider") -> dict:
        """Get configuration schema for a provider."""
        schemas = {
            MonitoringProvider.DATADOG: {
                "required": ["api_key", "app_key"],
                "optional": ["site", "metric_prefix", "tags"],
                "fields": {
                    "api_key": {"type": "string", "description": "DataDog API key"},
                    "app_key": {"type": "string", "description": "DataDog application key"},
                    "site": {
                        "type": "string",
                        "description": "DataDog site (datadoghq.com, datadoghq.eu, etc.)",
                        "default": "datadoghq.com",
                    },
                    "metric_prefix": {
                        "type": "string",
                        "description": "Prefix for all metric names",
                        "default": "synkora.loadtest",
                    },
                    "tags": {
                        "type": "array",
                        "description": "Default tags for all metrics",
                        "default": [],
                    },
                },
            },
            MonitoringProvider.OPENTELEMETRY: {
                "required": ["endpoint"],
                "optional": ["headers", "protocol", "resource_attributes"],
                "fields": {
                    "endpoint": {"type": "string", "description": "OTLP endpoint URL"},
                    "headers": {"type": "object", "description": "HTTP headers for authentication"},
                    "protocol": {
                        "type": "string",
                        "description": "Protocol: grpc or http",
                        "default": "http",
                    },
                    "resource_attributes": {
                        "type": "object",
                        "description": "Resource attributes for OTLP",
                        "default": {},
                    },
                },
            },
            MonitoringProvider.GRAFANA_CLOUD: {
                "required": ["prometheus_url", "username", "api_key"],
                "optional": ["metric_prefix"],
                "fields": {
                    "prometheus_url": {"type": "string", "description": "Grafana Cloud Prometheus URL"},
                    "username": {"type": "string", "description": "Grafana Cloud username (instance ID)"},
                    "api_key": {"type": "string", "description": "Grafana Cloud API key"},
                    "metric_prefix": {
                        "type": "string",
                        "description": "Prefix for metric names",
                        "default": "synkora_loadtest",
                    },
                },
            },
            MonitoringProvider.PROMETHEUS: {
                "required": ["pushgateway_url"],
                "optional": ["job_name", "basic_auth"],
                "fields": {
                    "pushgateway_url": {"type": "string", "description": "Prometheus Pushgateway URL"},
                    "job_name": {
                        "type": "string",
                        "description": "Job name for metrics",
                        "default": "synkora_loadtest",
                    },
                    "basic_auth": {
                        "type": "object",
                        "description": "Basic auth credentials",
                        "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
                    },
                },
            },
            MonitoringProvider.WEBHOOK: {
                "required": ["url"],
                "optional": ["method", "headers", "batch_size"],
                "fields": {
                    "url": {"type": "string", "description": "Webhook URL"},
                    "method": {"type": "string", "description": "HTTP method", "default": "POST"},
                    "headers": {"type": "object", "description": "HTTP headers", "default": {}},
                    "batch_size": {
                        "type": "integer",
                        "description": "Number of metrics per batch",
                        "default": 100,
                    },
                },
            },
            MonitoringProvider.SLACK: {
                "required": ["webhook_url"],
                "optional": ["channel", "notify_on"],
                "fields": {
                    "webhook_url": {"type": "string", "description": "Slack webhook URL"},
                    "channel": {"type": "string", "description": "Override channel"},
                    "notify_on": {
                        "type": "array",
                        "description": "Events to notify on",
                        "default": ["test_complete", "test_failed"],
                    },
                },
            },
            MonitoringProvider.PAGERDUTY: {
                "required": ["routing_key"],
                "optional": ["severity", "component"],
                "fields": {
                    "routing_key": {"type": "string", "description": "PagerDuty routing key"},
                    "severity": {
                        "type": "string",
                        "description": "Default severity",
                        "default": "warning",
                    },
                    "component": {
                        "type": "string",
                        "description": "Component name",
                        "default": "load-testing",
                    },
                },
            },
        }

        return schemas.get(provider, {"required": [], "optional": [], "fields": {}})
