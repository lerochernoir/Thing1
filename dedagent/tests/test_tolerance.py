import json
from datetime import date
from decimal import Decimal

import pytest

from dedagent.cli import main
from dedagent.models import Dataset, InputError, norm_header, parse_amount, parse_date


@pytest.mark.parametrize("raw,expected", [
    ("1234.5", "1234.50"), ("$1,234.50", "1234.50"), (" $ 12 ", "12.00"),
    ("-$12.00", "-12.00"), ("(12.00)", "-12.00"), ("($1,000)", "-1000.00"),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["2026-06-30", "06/30/2026", "6/30/26", "2026/06/30",
                                 "06-30-2026"])
def test_parse_date_formats(raw):
    assert parse_date(raw) == date(2026, 6, 30)


def test_norm_header():
    assert norm_header("  Invoice ID ") == norm_header("Invoice-Id") == "invoice_id"
    assert norm_header("DEDUCTION_CODE") == "deduction_code"


def write(d, name, text):
    (d / name).write_text(text.strip() + "\n")


@pytest.fixture
def messy(tmp_path):
    """Retailer-style export: odd headers, $ amounts, US dates, negative deductions."""
    d = tmp_path / "messy"
    d.mkdir()
    write(d, "deductions.csv", '''
Deduction #,Customer,Inv #, Deduction Code ,Amount,Deduction Date,Memo
D1,Acme Mart,INV-1,short,"($1,000.00)",07/15/2026,short 10 cs
D2,Acme Mart,INV-1,PRICE,-$50.00,7/16/26,
''')
    write(d, "invoices.csv", '''
INVOICE ID,PO NUMBER,Customer,SKU,Invoice Date,Qty Billed,Unit Price,Invoice Total
INV-1,PO-1,Acme Mart,SKU1,06/01/2026,"1,000",$10.00,"$10,000.00"
''')
    write(d, "purchase_orders.csv", '''
PO Number,Customer,SKU,Qty Ordered,Agreed Unit Cost,Must Arrive By
PO-1,Acme Mart,SKU1,1000,$10.00,06/10/2026
''')
    write(d, "pods.csv", '''
POD ID,Inv #,Delivered,Qty Signed,Exceptions,Signed By
POD-1,INV-1,6/9/2026,"1,000",,J. Doe
''')
    cols = {"deductions": {"Deduction #": "deduction_id", "Inv #": "invoice_id"},
            "pods": {"Inv #": "invoice_id", "Delivered": "delivered_date"}}
    (tmp_path / "cols.json").write_text(json.dumps(cols))
    return d, tmp_path / "cols.json", cols


def test_messy_files_load_with_column_map(messy):
    d, _, cols = messy
    ds = Dataset.load(d, cols)
    d1, d2 = ds.deductions
    assert (d1.code, d1.amount) == ("SHORT", Decimal("1000.00"))  # negative -> magnitude
    assert d2.deduction_date == date(2026, 7, 16)
    assert ds.invoices["INV-1"][0].qty_billed == 1000
    assert ds.pos["PO-1"][0].must_arrive_by == date(2026, 6, 10)
    assert ds.pods["INV-1"][0].delivered_date == date(2026, 6, 9)


def test_without_map_reports_missing_column(messy):
    d, _, _ = messy
    with pytest.raises(InputError, match="deductions.csv: missing required column.*deduction_id"):
        Dataset.load(d)


def test_cli_columns_flag(messy, tmp_path):
    d, cols_file, _ = messy
    out = tmp_path / "out"
    assert main(["run", "--data", str(d), "--out", str(out), "--columns", str(cols_file)]) == 0
    rows = (out / "verdicts.csv").read_text().splitlines()
    assert rows[1].startswith("D1,") and ",INVALID," in rows[1]  # POD clean, signed full


def test_cli_bad_columns_file(messy, tmp_path, capsys):
    d, cols_file, _ = messy
    cols_file.write_text("{not json")
    assert main(["run", "--data", str(d), "--out", str(tmp_path / "o"),
                 "--columns", str(cols_file)]) == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_unknown_file_key_in_column_map(messy):
    d, _, _ = messy
    with pytest.raises(InputError, match="unknown file key"):
        Dataset.load(d, {"invoice": {}})


def test_fractional_qty_rejected(messy):
    d, _, cols = messy
    p = d / "pods.csv"
    p.write_text(p.read_text().replace('"1,000"', "999.5"))
    with pytest.raises(InputError, match="whole number"):
        Dataset.load(d, cols)
