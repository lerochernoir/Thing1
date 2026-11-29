import json

import pytest

from dedagent.cli import main
from dedagent.models import Dataset, InputError
from dedagent.rules import INVALID, NEEDS_REVIEW, evaluate


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    (d / "invoices.csv").write_text("invoice_id,po_number,qty_billed,unit_price\nI,P,10,1.00\n")
    (d / "purchase_orders.csv").write_text("po_number,agreed_unit_cost,must_arrive_by\n"
                                           "P,1.00,2026-06-10\n")
    (d / "pods.csv").write_text("invoice_id,delivered_date,qty_signed\nI,2026-06-09,10\n")
    (d / "deductions.csv").write_text(
        "deduction_id,invoice_id,deduction_code,amount\n"
        "D1,I,S01,5\nD2,I,shrt,6\nD3,I,LT,7\nD4,I,PROMO,8\nD5,I,SHORT,9\nD6,I,S01,5\n")
    return d


def test_code_map_remaps_and_unmapped_stays_review(data):
    vs = {v.deduction.deduction_id: v for v in
          evaluate(Dataset.load(data), {"S01": "SHORT", "SHRT": "short", "lt": "LATE"})}
    assert vs["D1"].verdict == INVALID and vs["D1"].deduction.code == "SHORT"
    assert vs["D1"].deduction.retailer_code == "S01"
    assert vs["D2"].verdict == INVALID  # keys and targets case-insensitive
    assert vs["D3"].verdict == INVALID and vs["D3"].rule == "LATE_ON_TIME"
    assert (vs["D4"].verdict, vs["D4"].rule) == (NEEDS_REVIEW, "UNKNOWN_CODE")
    assert vs["D5"].deduction.retailer_code == ""  # canonical code untouched
    assert vs["D6"].rule == "DUPLICATE"  # duplicate check uses mapped code


def test_without_map_retailer_codes_need_review(data):
    vs = evaluate(Dataset.load(data))
    assert [v.verdict for v in vs[:4]] == [NEEDS_REVIEW] * 4


def test_bad_target_rejected(data):
    with pytest.raises(InputError, match="'X1' maps to 'REFUND'"):
        evaluate(Dataset.load(data), {"X1": "REFUND"})


def test_cli_codes_flag(data, tmp_path):
    cm = tmp_path / "codes.json"
    cm.write_text(json.dumps({"S01": "SHORT"}))
    out = tmp_path / "out"
    assert main(["run", "--data", str(data), "--out", str(out), "--codes", str(cm)]) == 0
    row = (out / "verdicts.csv").read_text().splitlines()[1].split(",")
    assert row[:7] == ["D1", "", "I", "", "SHORT", "S01", "5.00"] and "INVALID" in row
