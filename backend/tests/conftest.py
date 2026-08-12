"""Pytest fixtures — bootstraps a test tenant and shares the auth token.

Runs against the LIVE Docker deployment on http://localhost:8000.
"""

import json
import os
import subprocess
import time
from typing import Iterator

import httpx
import pytest


API_BASE = os.environ.get("TRD_TEST_API_BASE", "http://127.0.0.1:8000")
BOOTSTRAP_CMD = [
    "docker",
    "exec",
    "sales-bot-api",
    "python",
    "tests/bootstrap.py",
]


def _bootstrap() -> dict:
    result = subprocess.run(BOOTSTRAP_CMD, capture_output=True, text=True, timeout=60)
    # The container prints Langfuse warning to stdout before the JSON blob;
    # extract the last JSON line.
    stdout = (result.stdout or "").strip().splitlines()
    if not stdout:
        raise RuntimeError(
            f"Bootstrap failed. stderr:\n{result.stderr}"
        )
    for line in reversed(stdout):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            return json.loads(line)
    raise RuntimeError(f"Bootstrap did not return JSON. stdout:\n{result.stdout}")


@pytest.fixture(scope="session")
def bootstrap() -> dict:
    return _bootstrap()


@pytest.fixture(scope="session")
def auth_headers(bootstrap: dict) -> dict:
    return {
        "Authorization": f"Bearer {bootstrap['access_token']}",
        "Content-Type": "application/json",
    }


@pytest.fixture(scope="session")
def tenant_id(bootstrap: dict) -> str:
    return bootstrap["tenant_id"]


@pytest.fixture(scope="session")
def client(auth_headers) -> Iterator[httpx.Client]:
    with httpx.Client(
        base_url=API_BASE,
        headers=auth_headers,
        timeout=30.0,
    ) as c:
        yield c


@pytest.fixture(scope="session")
def public_client() -> Iterator[httpx.Client]:
    """Client without auth headers — for public endpoints (health, webhooks)."""
    with httpx.Client(base_url=API_BASE, timeout=30.0) as c:
        yield c


def wait_for_api(timeout: int = 30) -> None:
    """Wait until /health returns 200."""
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            r = httpx.get(f"{API_BASE}/health", timeout=5.0)
            if r.status_code == 200:
                return
            last_error = f"status={r.status_code}"
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
        time.sleep(1)
    raise RuntimeError(f"API did not become healthy within {timeout}s. Last error: {last_error}")


@pytest.fixture(scope="session", autouse=True)
def _wait_for_api():
    wait_for_api()
