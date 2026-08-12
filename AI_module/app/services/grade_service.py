"""Grade threshold classification (Support Bot Script §17 "Grade thresholds").

Grades themselves live on Engine Room's CRM order record (an arbitrary
``grade`` key in the dict ``CrmClient.get_orders``/``GET /crm/orders``
returns, per ARCHITECTURE.md §3.1 -- the contract table doesn't promise this
field is always present, so callers must treat it as optional). This module
only classifies a grade against the product's configured thresholds
(``CustomerConfig.grade_failure_threshold``/``grade_low_threshold``) -- pure,
no I/O, no hardcoded numbers per Onboarding Guide §14 "no hardcoded values".
"""

from __future__ import annotations

FAILURE = "failure"
LOW = "low"
PASS = "pass"


def classify_grade(
    grade: float | None,
    *,
    failure_threshold: float | None,
    low_threshold: float | None,
) -> str | None:
    """Classify ``grade`` against configured thresholds.

    Returns ``None`` when either the grade or both thresholds are missing --
    there is nothing to classify against, and guessing a default threshold
    would violate the "nothing hardcoded" rule. When only one threshold is
    configured, classification still runs against that one.
    """
    if grade is None:
        return None
    if failure_threshold is None and low_threshold is None:
        return None

    if failure_threshold is not None and grade <= failure_threshold:
        return FAILURE
    if low_threshold is not None and grade <= low_threshold:
        return LOW
    return PASS
