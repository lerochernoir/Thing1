from pathlib import Path

import pytest

from dedagent.cli import main
from dedagent.models import Dataset, InputError
from dedagent.synth import generate


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    generate(d, seed=7, n_deductions=20)
    return d


def edit(path: Path, old: str, new: str, count: int = 1):
    s = path.read_text()
    assert old in s, old
    path.write_text(s.replace(old, new, count))


def first_value(path: Path, col: str) -> str:
    header, row = path.read_text().splitlines()[:2]
    return row.split(",")[header.split(",").index(col)]


def test_missing_column(data):
    edit(data / "pods.csv", "qty_signed", "qty_sgnd")
    with pytest.raises(InputError, match=r"pods.csv: missing required column\(s\): qty_signed"):
        Dataset.load(data)


def test_bad_number_names_file_row_column(data):
    amt = first_value(data / "deductions.csv", "amount")
    edit(data / "deductions.csv", f",{amt},", ",twelve,")
    with pytest.raises(InputError, match=r"deductions.csv row 2, column 'amount': .*'twelve'"):
        Dataset.load(data)


def test_bad_date(data):
    d = first_value(data / "purchase_orders.csv", "must_arrive_by")
    edit(data / "purchase_orders.csv", d, "2026-13-45")
    with pytest.raises(InputError, match=r"purchase_orders.csv row 2, column 'must_arrive_by'"):
        Dataset.load(data)


def test_blank_id(data):
    inv = first_value(data / "invoices.csv", "invoice_id")
    edit(data / "invoices.csv", f"\n{inv},", "\n,")
    with pytest.raises(InputError, match=r"invoices.csv row 2, column 'invoice_id': required"):
        Dataset.load(data)


@pytest.mark.parametrize("fname,col,what", [("invoices.csv", "invoice_id", "invoice line"),
                                            ("purchase_orders.csv", "po_number", "PO line")])
def test_duplicate_ids(data, fname, col, what):
    path = data / fname
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines + [lines[1]]) + "\n")
    with pytest.raises(InputError, match=rf"{fname} row {len(lines) + 1}: duplicate {what} "
                                         r".*first seen on row 2"):
        Dataset.load(data)


def test_negative_qty(data):
    q = first_value(data / "invoices.csv", "qty_billed")
    s = (data / "invoices.csv").read_text().splitlines()
    s[1] = s[1].replace(f",{q},", f",-{q},", 1)
    (data / "invoices.csv").write_text("\n".join(s) + "\n")
    with pytest.raises(InputError, match="must not be negative"):
        Dataset.load(data)


def test_cli_reports_error_without_traceback(data, tmp_path, capsys):
    (data / "pods.csv").unlink()
    rc = main(["run", "--data", str(data), "--out", str(tmp_path / "out")])
    err = capsys.readouterr().err
    assert rc == 2
    assert "dedagent: error: missing input file" in err and "Traceback" not in err


def test_cli_missing_data_dir(tmp_path, capsys):
    assert main(["run", "--data", str(tmp_path / "nope"), "--out", str(tmp_path / "o")]) == 2
    assert "data directory not found" in capsys.readouterr().err


def test_blank_lines_ignored(data):
    p = data / "deductions.csv"
    p.write_text(p.read_text() + "\n,,,,,,\n")
    assert len(Dataset.load(data).deductions) == 20
