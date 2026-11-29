from datetime import date
from decimal import Decimal

import pytest

from dedagent.models import POD, Dataset, Deduction, Invoice, PurchaseOrder
from dedagent.rules import INVALID, NEEDS_REVIEW, PARTIAL, VALID, Line, evaluate
from dedagent.rules import evaluate_one as _evaluate_one


def evaluate_one(d, inv, po, pod):
    """Single-line helper matching the original v1 call shape."""
    return _evaluate_one(d, [Line(inv.sku if inv else "", inv, po, pod)])


def ded(code="SHORT", amount="100.00", inv="INV-1", did="D1"):
    return Deduction(did, "Retailer", inv, code, Decimal(amount), date(2026, 7, 1))


INV = Invoice("INV-1", "PO-1", "Retailer", "SKU", date(2026, 6, 1), 100, Decimal("10.00"))
PO = PurchaseOrder("PO-1", "Retailer", "SKU", 100, Decimal("10.00"), date(2026, 6, 10))


def pod(qty=100, exc="", delivered=date(2026, 6, 10)):
    return POD("POD-1", "INV-1", delivered, qty, exc, "J. Doe")


@pytest.mark.parametrize("qty,exc,amount,expected,disputable", [
    (100, "", "100.00", INVALID, "100.00"),        # signed in full, clean
    (101, "", "100.00", INVALID, "100.00"),        # signed over
    (90, "", "100.00", VALID, "0"),                # 10 short x $10 = $100: exactly supported
    (95, "", "40.00", VALID, "0"),                 # claim under shortage value
    (95, "", "100.00", PARTIAL, "50.00"),          # 5 short = $50 supported, $50 excess
    (100, "2 cs crushed", "100.00", VALID, "0"),   # exception noted
    (95, "2 cs crushed", "100.00", VALID, "0"),    # exception: shortage not quantifiable
])
def test_short(qty, exc, amount, expected, disputable):
    v = evaluate_one(ded("SHORT", amount=amount), INV, PO, pod(qty, exc))
    assert v.verdict == expected
    assert v.disputable_amount == Decimal(disputable)


@pytest.mark.parametrize("price,amount,expected,disputable", [
    ("10.00", "100.00", INVALID, "100.00"),   # at PO cost
    ("9.50", "100.00", INVALID, "100.00"),    # below PO cost
    ("10.50", "50.00", VALID, "0"),           # overcharge 0.50 x 100 = $50: exactly supported
    ("10.50", "30.00", VALID, "0"),           # claim within overcharge
    ("10.50", "80.00", PARTIAL, "30.00"),     # $50 supported, $30 excess
    ("10.01", "100.00", PARTIAL, "99.00"),    # was VALID before PRICE_OVERCLAIM: $1 supported
])
def test_price(price, amount, expected, disputable):
    inv = Invoice("INV-1", "PO-1", "R", "SKU", date(2026, 6, 1), 100, Decimal(price))
    v = evaluate_one(ded("PRICE", amount=amount), inv, PO, None)
    assert (v.verdict, v.disputable_amount) == (expected, Decimal(disputable))
    if expected == PARTIAL:
        assert v.rule == "PRICE_OVERCLAIM"


@pytest.mark.parametrize("delivered,expected", [(date(2026, 6, 10), INVALID),
                                                (date(2026, 6, 8), INVALID),
                                                (date(2026, 6, 11), VALID)])
def test_late(delivered, expected):
    assert evaluate_one(ded("LATE"), INV, PO, pod(delivered=delivered)).verdict == expected


def test_missing_docs_and_unknown_code():
    assert evaluate_one(ded("SHORT"), INV, PO, None).verdict == NEEDS_REVIEW
    v = evaluate_one(ded("PRICE"), None, None, None)
    assert v.verdict == NEEDS_REVIEW and v.missing == ["invoice INV-1"]
    assert evaluate_one(ded("LATE"), INV, None, pod()).rule == "MISSING_DOCS"
    v = evaluate_one(ded("PROMO"), INV, PO, pod())
    assert (v.verdict, v.rule) == (NEEDS_REVIEW, "UNKNOWN_CODE")


def test_duplicate_flags_second_only():
    # First is a legit (VALID) shortage; the re-take is INVALID as a duplicate.
    ds = Dataset(
        deductions=[ded("SHORT", did="D1"), ded("SHORT", did="D2"),
                    # D3: same invoice+code, different amount -> judged on merits
                    ded("SHORT", amount="50.00", did="D3")],
        invoices={"INV-1": [INV]}, pos={"PO-1": [PO]}, pods={"INV-1": [pod(qty=90)]})
    v1, v2, v3 = evaluate(ds)
    assert v1.verdict == VALID
    assert (v2.verdict, v2.rule, v2.duplicate_of) == (INVALID, "DUPLICATE", "D1")
    assert v2.disputable_amount == Decimal("100.00")
    assert v3.verdict == VALID  # $50 claim within $100 documented shortage


def test_partial_packet_and_summary(tmp_path):
    from dedagent.report import summarize, write_outputs
    ds = Dataset(deductions=[ded("SHORT", amount="100.00", did="P1")],
                 invoices={"INV-1": [INV]}, pos={"PO-1": [PO]}, pods={"INV-1": [pod(qty=95)]})
    verdicts = evaluate(ds)
    s = write_outputs(verdicts, tmp_path, "Supplier")
    assert s["packets"] == 1 and (tmp_path / "packets" / "dispute_P1.pdf").exists()
    assert summarize(verdicts)["by_verdict"][PARTIAL] == (1, Decimal("100.00"), Decimal("50.00"))
    assert s["total_disputable"] == Decimal("50.00")
