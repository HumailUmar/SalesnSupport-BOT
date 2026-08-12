"""Test Result Model — granular load test metric data points."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class MetricType(StrEnum):
    """Types of metrics captured during load tests."""

    HTTP_REQ_DURATION = "http_req_duration"
    HTTP_REQ_BLOCKED = "http_req_blocked"
    HTTP_REQ_CONNECTING = "http_req_connecting"
    HTTP_REQ_TLS_HANDSHAKING = "http_req_tls_handshaking"
    HTTP_REQ_SENDING = "http_req_sending"
    HTTP_REQ_WAITING = "http_req_waiting"
    HTTP_REQ_RECEIVING = "http_req_receiving"
    HTTP_REQ_FAILED = "http_req_failed"
    HTTP_REQS = "http_reqs"
    VUS = "vus"
    VUS_MAX = "vus_max"
    DATA_RECEIVED = "data_received"
    DATA_SENT = "data_sent"
    ITERATIONS = "iterations"
    ITERATION_DURATION = "iteration_duration"
    TTFT = "ttft"
    TOKENS_PER_SEC = "tokens_per_sec"
    TOTAL_TOKENS = "total_tokens"
    INPUT_TOKENS = "input_tokens"
    OUTPUT_TOKENS = "output_tokens"
    ERRORS = "errors"
    ERROR_RATE = "error_rate"
    STREAM_CHUNKS = "stream_chunks"
    STREAM_DURATION = "stream_duration"

class PercentileType(StrEnum):
    """Percentile types for metric aggregation."""

    P50 = "p50"
    P75 = "p75"
    P90 = "p90"
    P95 = "p95"
    P99 = "p99"
    AVG = "avg"
    MIN = "min"
    MAX = "max"
    COUNT = "count"
    RATE = "rate"

class TestResult(MongoBaseDocument):
    """Granular load-test metric data point (time-series) for real-time visualization and analysis."""

    test_run_id: str
    timestamp: datetime
    metric_type: MetricType
    metric_value: float
    percentile: PercentileType | None = None
    tags: dict[str, Any] | None = None

    class Settings:
        name = "test_results"
        indexes = [
            IndexModel(["test_run_id", "timestamp"], name="ix_test_results_run_timestamp"),
            IndexModel(["test_run_id", "metric_type"], name="ix_test_results_run_metric"),
            IndexModel(["test_run_id", "metric_type", "timestamp"], name="ix_test_results_run_metric_time"),
        ]
