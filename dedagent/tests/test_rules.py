from datetime import date
from decimal import Decimal

import pytest

from dedagent.models import POD, Dataset, Deduction, Invoice, PurchaseOrder
from dedagent.rules import INVALID, NEEDS_REVIEW, VALID, evaluate, evaluate_one


def ded(code="SHORT", amount="100.00", inv="INV-1", did="D1"):
    return Deduction(did, "Retailer", inv, code, Decimal(amount), date(2026, 7, 1))


INV = Invoice("INV-1", "PO-1", "Retailer", "SKU", date(2026, 6, 1), 100, Decimal("10.00"))
PO = PurchaseOrder("PO-1", "Retailer", "SKU", 100, Decimal("10.00"), date(2026, 6, 10))


def pod(qty=100, exc="", delivered=date(2026, 6, 10)):
    return POD("POD-1", "INV-1", delivered, qty, exc, "J. Doe")


@pytest.mark.parametrize("qty,exc,expected", [
    (100, "", INVALID),          # signed in full, clean
    (101, "", INVALID),          # signed over
    (95, "", VALID),             # signed short
    (100, "2 cs crushed", VALID),  # exception noted
])
def test_short(qty, exc, expected):
    v = evaluate_one(ded("SHORT"), INV, PO, pod(qty, exc))
    assert v.verdict == expected
    assert v.disputable_amount == (Decimal("100.00") if expected == INVALID else 0)


@pytest.mark.parametrize("price,expected", [("10.00", INVALID), ("9.50", INVALID),
                                            ("10.01", VALID)])
def test_price(price, expected):
    inv = Invoice("INV-1", "PO-1", "R", "SKU", date(2026, 6, 1), 100, Decimal(price))
    assert evaluate_one(ded("PRICE"), inv, PO, None).verdict == expected


@pytest.mark.parametrize("delivered,expected", [(date(2026, 6, 10), INVALID),
                                                (date(2026, 6, 8), INVALID),
                                                (date(2026, 6, 11), VALID)])
def test_late(delivered, expected):
    assert evaluate_one(ded("LATE"), INV, PO, pod(delivered=delivered)).verdict == expected


def test_missing_docs_and_unknown_code():
    assert evaluate_one(ded("SHORT"), INV, PO, None).verdict == NEEDS_REVIEW
    assert evaluate_one(ded("PRICE"), None, None, None).verdict == NEEDS_REVIEW
    assert evaluate_one(ded("LATE"), INV, None, pod()).rule == "MISSING_DOCS"
    v = evaluate_one(ded("PROMO"), INV, PO, pod())
    assert (v.verdict, v.rule) == (NEEDS_REVIEW, "UNKNOWN_CODE")


def test_duplicate_flags_second_only():
    # First is a legit (VALID) shortage; the re-take is INVALID as a duplicate.
    ds = Dataset(
        deductions=[ded("SHORT", did="D1"), ded("SHORT", did="D2"),
                    ded("SHORT", amount="50.00", did="D3")],
        invoices={"INV-1": INV}, pos={"PO-1": PO}, pods={"INV-1": pod(qty=90)})
    v1, v2, v3 = evaluate(ds)
    assert v1.verdict == VALID
    assert (v2.verdict, v2.rule, v2.duplicate_of) == (INVALID, "DUPLICATE", "D1")
    assert v2.disputable_amount == Decimal("100.00")
    assert v3.verdict == VALID  # different amount -> not a duplicate
