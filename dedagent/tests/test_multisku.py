"""Multi-SKU invoices: rules evaluate per line; single-SKU files keep working."""
from decimal import Decimal

import pytest

from dedagent.models import Dataset, InputError
from dedagent.rules import INVALID, NEEDS_REVIEW, PARTIAL, VALID, evaluate


def write(d, name, text):
    (d / name).write_text(text.strip() + "\n")


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    # INV-1 has two lines. SKU A: delivered in full, on time, at PO cost.
    # SKU B: 4 short (x $5.50 billed = $22), billed $5.50 vs PO $5.00, 2 days late.
    write(d, "invoices.csv", """
invoice_id,po_number,customer,sku,invoice_date,qty_billed,unit_price
INV-1,PO-1,R,A,2026-06-01,10,10.00
INV-1,PO-1,R,B,2026-06-01,20,5.50
""")
    write(d, "purchase_orders.csv", """
po_number,customer,sku,qty_ordered,agreed_unit_cost,must_arrive_by
PO-1,R,A,10,10.00,2026-06-10
PO-1,R,B,20,5.00,2026-06-08
""")
    write(d, "pods.csv", """
pod_id,invoice_id,sku,delivered_date,qty_signed,exceptions,signed_by
P1,INV-1,A,2026-06-10,10,,X
P2,INV-1,B,2026-06-10,16,,X
""")
    return d


def run(d, rows):
    write(d, "deductions.csv", "deduction_id,customer,invoice_id,sku,deduction_code,amount\n"
          + "\n".join(rows))
    return {v.deduction.deduction_id: v for v in evaluate(Dataset.load(d))}


def test_per_line_verdicts(data):
    v = run(data, ["S-A,R,INV-1,A,SHORT,50", "S-B,R,INV-1,B,SHORT,25",
                   "P-A,R,INV-1,A,PRICE,5", "P-B,R,INV-1,B,PRICE,10",
                   "L-A,R,INV-1,A,LATE,3", "L-B,R,INV-1,B,LATE,3"])
    assert v["S-A"].verdict == INVALID
    assert (v["S-B"].verdict, v["S-B"].disputable_amount) == (PARTIAL, Decimal("3.00"))
    assert v["P-A"].verdict == INVALID and v["P-B"].verdict == VALID
    assert v["L-A"].verdict == INVALID and v["L-B"].verdict == VALID
    assert [ln.sku for ln in v["S-B"].lines] == ["B"]


def test_invoice_level_deduction_combines_lines(data):
    v = run(data, ["S,R,INV-1,,SHORT,30", "S2,R,INV-1,,SHORT,20", "P,R,INV-1,,PRICE,10",
                   "L,R,INV-1,,LATE,3"])
    # Only B is short: supported $22 -> $30 claim is PARTIAL ($8), $20 claim VALID.
    assert (v["S"].verdict, v["S"].disputable_amount) == (PARTIAL, Decimal("8.00"))
    assert v["S2"].verdict == VALID
    assert v["P"].verdict == VALID  # $10 claim = SKU B overcharge (0.50 x 20)
    assert v["L"].verdict == VALID
    assert len(v["S"].lines) == 2


def test_invoice_level_price_overclaim_sums_overbilled_lines(data):
    v = run(data, ["P,R,INV-1,,PRICE,25"])["P"]
    # Only SKU B is overbilled: (5.50 - 5.00) x 20 = $10 supported; SKU A adds nothing.
    assert (v.verdict, v.rule, v.disputable_amount) == (PARTIAL, "PRICE_OVERCLAIM",
                                                        Decimal("15.00"))


def test_unknown_sku_is_missing_docs(data):
    v = run(data, ["X,R,INV-1,ZZZ,SHORT,10"])["X"]
    assert (v.verdict, v.rule) == (NEEDS_REVIEW, "MISSING_DOCS")
    assert any("SKU ZZZ" in m for m in v.missing)


def test_missing_pod_for_one_line(data):
    p = data / "pods.csv"
    p.write_text("\n".join(p.read_text().splitlines()[:2]) + "\n")  # drop SKU B POD
    v = run(data, ["S,R,INV-1,,SHORT,10", "SA,R,INV-1,A,SHORT,10"])
    assert v["S"].verdict == NEEDS_REVIEW and "(SKU B)" in v["S"].reason
    assert v["SA"].verdict == INVALID


def test_duplicate_key_includes_sku(data):
    v = run(data, ["D1,R,INV-1,A,SHORT,10", "D2,R,INV-1,B,SHORT,10", "D3,R,INV-1,A,SHORT,10"])
    assert v["D2"].rule != "DUPLICATE"
    assert (v["D3"].rule, v["D3"].duplicate_of) == ("DUPLICATE", "D1")


def test_duplicate_invoice_line_rejected(data):
    write(data, "deductions.csv", "deduction_id,invoice_id,deduction_code,amount\nD,INV-1,SHORT,1")
    p = data / "invoices.csv"
    p.write_text(p.read_text() + "INV-1,PO-1,R,A,2026-06-01,1,1.00\n")
    with pytest.raises(InputError, match=r"duplicate invoice line 'INV-1 / SKU A'"):
        Dataset.load(data)


def test_single_sku_pod_without_sku_column_still_matches(tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    write(d, "invoices.csv", "invoice_id,po_number,sku,qty_billed,unit_price\nI,P,A,10,1.00")
    write(d, "purchase_orders.csv", "po_number,sku,agreed_unit_cost,must_arrive_by\n"
                                    "P,A,1.00,2026-06-10")
    write(d, "pods.csv", "invoice_id,delivered_date,qty_signed\nI,2026-06-09,10")
    write(d, "deductions.csv", "deduction_id,invoice_id,deduction_code,amount\n"
                               "D1,I,SHORT,5\nD2,I,LATE,5\nD3,I,PRICE,5")
    assert [v.verdict for v in evaluate(Dataset.load(d))] == [INVALID] * 3
