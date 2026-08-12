"""Makes `tests/unit/` runnable without the live stack.

`tests/conftest.py` declares a session-scoped **autouse** `_wait_for_api`
fixture that blocks until `http://127.0.0.1:8000` responds, and bootstraps a
tenant via `docker exec sales-bot-api`. That is right for the integration suite
above, but it means *every* test in the tree — including pure unit tests that
never open a socket — fails after a 30-second timeout unless the whole
deployment is running.

Redefining the fixture here overrides the parent's for this directory only
(pytest resolves fixtures innermost-first). The integration tests are untouched
and still wait for the API as before.

Run these with:  pytest tests/unit
"""

import pytest


@pytest.fixture(scope="session", autouse=True)
def _wait_for_api():
    """No-op override — nothing in this directory talks to the API."""
    return None
