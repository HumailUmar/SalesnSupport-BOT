"""TRD §4.2 — Negotiation Stage Manager tests (N1-N20).

Verifies the 13-stage flow, exact TRD wording, break-even enforcement, and
urgent-order branching.
"""

import subprocess


# -----------------------------------------------------------------------------
# N1-N14 — Stage config: TRD 13 stages exist with correct semantics
# -----------------------------------------------------------------------------
def test_negotiation_has_exactly_13_stages():
    """N1 — 13 stages defined per TRD §4.2.1."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.negotiation_service import NegotiationService as N;"
            "print(len(N.NEGOTIATION_STAGES), sorted(N.NEGOTIATION_STAGES.keys()))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "13 [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]"


def test_stage_config_kinds_match_trd():
    """N16 — USP stages hold price; price stages may drop it."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.negotiation_service import NegotiationService as N;"
            "import json;"
            "print(json.dumps({s: N.NEGOTIATION_STAGES[s]['kind'] for s in range(1, 14)}))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    kinds = json.loads(stdout)
    # Per TRD: 1=price(open), 2=usp, 3=usp(50/50), 4=usp(urgent), 5=price(10%),
    # 6=price(Extra Amount 2), 7=usp(portal), 8=price(Fixed), 9=usp(freelance),
    # 10=price(Fixed - D1), 11=usp(ask budget), 12=price(accept), 13=price(accept)
    assert kinds["1"] == "price"
    assert kinds["2"] == "usp"
    assert kinds["3"] == "usp"       # 50/50 is a payment offer, not a price drop
    assert kinds["4"] == "usp"       # urgent full-upfront
    assert kinds["5"] == "price"     # 10% loyalty
    assert kinds["6"] == "price"     # Extra Amount 2
    assert kinds["7"] == "usp"       # portal management
    assert kinds["8"] == "price"     # Fixed cost
    assert kinds["9"] == "usp"       # freelance USP
    assert kinds["10"] == "price"    # Fixed - Discount 1
    assert kinds["11"] == "usp"      # ask for budget
    assert kinds["12"] == "price"    # accept budget
    assert kinds["13"] == "price"    # accept below break-even


def test_stage_5_uses_10pct_literal():
    """N5 — Stage 5 applies a 10% loyalty discount off opening (Extra Amount 1)."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.negotiation_service import NegotiationService as N;"
            "print(N.NEGOTIATION_STAGES[5].get('discount_percentage_literal'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "10.0"


def test_stage_10_uses_first_discount_field():
    """N11 — Stage 10 pulls Discount 1 from the pricing rule."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.negotiation_service import NegotiationService as N;"
            "print(N.NEGOTIATION_STAGES[10].get('discount_percentage_field'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "first_discount"


# -----------------------------------------------------------------------------
# Stage-price computation (via in-container invocation)
# -----------------------------------------------------------------------------
_STAGE_PRICE_HARNESS = """
import asyncio
from types import SimpleNamespace
from src.services.negotiation_service import NegotiationService

class DummyDB:
    async def execute(self, *a, **kw):
        class R:
            def scalar_one_or_none(self_inner): return _pricing_rule
        return R()

_pricing_rule = SimpleNamespace(
    id="fake",
    opening_price=1200.0,
    second_offer=1000.0,
    third_offer=900.0,
    first_discount=800.0,     # absolute AED (< third_offer → used directly)
    second_discount=750.0,
    break_even_cost=700.0,
)

async def _price(stage, urgent=False, budget=None):
    neg = SimpleNamespace(
        pricing_rule_id="fake",
        current_price=1200.0,
        break_even_price=700.0,
        is_urgent=urgent,
        client_stated_budget=budget,
    )
    svc = NegotiationService(DummyDB())
    return await svc._calculate_stage_price(neg, stage)

async def main():
    out = {}
    for s in range(1, 14):
        out[s] = await _price(s)
    out["budget_at_break_even"] = await _price(12, budget=700.0)
    out["budget_below_be"] = await _price(13, budget=500.0)
    import json; print(json.dumps(out))

asyncio.run(main())
"""


def test_stage_prices_match_trd():
    """N2, N4, N5, N6, N8, N11-N14 — price at each stage matches TRD math."""
    result = subprocess.run(
        ["docker", "exec", "sales-bot-api", "python", "-c", _STAGE_PRICE_HARNESS],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    prices = json.loads(stdout)
    # Stage 1: opening
    assert prices["1"] == 1200.0
    # Stage 2 (USP hold)
    assert prices["2"] == 1200.0
    # Stages 3, 4, 7, 9, 11 hold price too
    assert prices["3"] == 1200.0
    assert prices["4"] == 1200.0
    assert prices["7"] == 1200.0
    assert prices["9"] == 1200.0
    assert prices["11"] == 1200.0
    # Stage 5: opening * 0.90 = 1080
    assert prices["5"] == 1080.0
    # Stage 6: Extra Amount 2 = 1000
    assert prices["6"] == 1000.0
    # Stage 8: Fixed Cost = 900
    assert prices["8"] == 900.0
    # Stage 10: Fixed - Discount 1 (800 stored as absolute price)
    assert prices["10"] == 800.0
    # Stage 12 with budget at break-even accepts it
    assert prices["budget_at_break_even"] == 700.0
    # Stage 13 with budget below break-even accepts it (500)
    assert prices["budget_below_be"] == 500.0


# -----------------------------------------------------------------------------
# N15/N19 — Never turn client away; below-break-even acceptance at stage 13
# -----------------------------------------------------------------------------
_ADVANCE_HARNESS = """
import asyncio
from types import SimpleNamespace
from src.services.negotiation_service import NegotiationService

class DummyDB:
    async def execute(self, *a, **kw):
        class R:
            def scalar_one_or_none(self_inner): return _pricing_rule
        return R()
    async def commit(self): pass
    async def refresh(self, obj): pass
    def add(self, obj): pass

_pricing_rule = SimpleNamespace(
    id="fake", opening_price=1200.0, second_offer=1000.0, third_offer=900.0,
    first_discount=800.0, second_discount=750.0, break_even_cost=700.0,
)

async def main():
    svc = NegotiationService(DummyDB())
    # Stage 13 with a below-break-even budget → should NOT clamp to break-even.
    neg = SimpleNamespace(
        pricing_rule_id="fake", current_price=700.0, break_even_price=700.0,
        is_urgent=False, client_stated_budget=500.0,
    )
    price = await svc._calculate_stage_price(neg, 13)
    print(price)

asyncio.run(main())
"""


def test_stage_13_accepts_below_break_even():
    """N14 — TRD §4.2.2: 'Never turn client away' → stage 13 keeps budget below BE."""
    result = subprocess.run(
        ["docker", "exec", "sales-bot-api", "python", "-c", _ADVANCE_HARNESS],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "500.0", f"Expected 500.0, got {stdout}"


# -----------------------------------------------------------------------------
# N1 — Exact TRD wording present in templates
# -----------------------------------------------------------------------------
def test_templates_match_trd_verbatim():
    """N1 — Key TRD phrases appear in the corresponding stage template."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "import asyncio, json\n"
            "from types import SimpleNamespace\n"
            "from src.services.negotiation_service import NegotiationService\n"
            "svc = NegotiationService(None)\n"
            "out = {}\n"
            "for s in range(1, 14):\n"
            "    neg = SimpleNamespace(current_stage=s, current_price=1000)\n"
            "    out[s] = svc._build_message_template(neg, {})\n"
            "print(json.dumps(out))\n",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    templates = json.loads(stdout)
    # TRD-verbatim phrases from §4.2.1
    assert "free plagiarism report" in templates["1"]
    assert "rigorous process" in templates["2"]
    assert "50/50 payment plan" in templates["3"]
    assert "full payment upfront" in templates["4"]
    assert "10% loyalty discount" in templates["5"]
    assert "revised rate" in templates["6"]
    assert "portal management" in templates["7"]
    assert "final structured offer" in templates["8"]
    assert "Freelance alternatives" in templates["9"] or "freelance alternatives" in templates["9"].lower()
    assert "one final reduction" in templates["10"]
    assert "budget" in templates["11"].lower()
    assert "confirm" in templates["12"].lower()
    assert "accommodate" in templates["13"].lower()
