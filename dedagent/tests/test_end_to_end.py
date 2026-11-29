import csv
from decimal import Decimal

from dedagent.cli import main
from dedagent.synth import generate


def test_generate_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    generate(a, seed=7, n_deductions=80)
    generate(b, seed=7, n_deductions=80)
    for name in ("deductions.csv", "invoices.csv", "purchase_orders.csv", "pods.csv"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    with open(a / "deductions.csv") as fh:
        assert len(list(csv.DictReader(fh))) == 80


def test_demo_outputs_reconcile(tmp_path):
    data, out = tmp_path / "data", tmp_path / "out"
    assert main(["demo", "--data", str(data), "--out", str(out)]) == 0

    with open(out / "verdicts.csv") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 80
    verdicts = {r["verdict"] for r in rows}
    assert {"INVALID", "VALID", "NEEDS_REVIEW"} <= verdicts <= {"INVALID", "PARTIAL", "VALID",
                                                                "NEEDS_REVIEW"}

    invalid = [r for r in rows if r["verdict"] == "INVALID"]
    partial = [r for r in rows if r["verdict"] == "PARTIAL"]
    pdfs = sorted(p.name for p in (out / "packets").glob("*.pdf"))
    assert pdfs == sorted(f"dispute_{r['deduction_id']}.pdf" for r in invalid + partial)
    assert all((out / "packets" / p).read_bytes().startswith(b"%PDF") for p in pdfs)

    # INVALID disputes the full amount, PARTIAL a positive part of it, others nothing.
    disputable = sum(Decimal(r["disputable_amount"]) for r in rows)
    for r in rows:
        amt, disp = Decimal(r["amount"]), Decimal(r["disputable_amount"])
        if r["verdict"] == "INVALID":
            assert disp == amt
        elif r["verdict"] == "PARTIAL":
            assert 0 < disp < amt
        else:
            assert disp == 0
    summary = (out / "summary.txt").read_text()
    assert f"{disputable:,.2f}" in summary
    assert any(r["rule"] == "DUPLICATE" for r in rows)


def test_seed7_exercises_every_rule(tmp_path):
    from dedagent.models import Dataset
    from dedagent.rules import evaluate
    from dedagent.profiles import load_profiles
    generate(tmp_path, seed=7, n_deductions=80)
    ds = Dataset.load(tmp_path)
    vs = evaluate(ds, profiles=load_profiles(tmp_path / "profiles"))
    assert any(v.deduction.retailer_code for v in vs)  # retailer codes mapped via profiles
    rules = {v.rule for v in vs}
    assert rules == {"DUPLICATE", "UNKNOWN_CODE", "MISSING_DOCS", "SHORT_POD_CLEAN",
                     "SHORT_OVERCLAIM", "SHORT_SUPPORTED", "PRICE_AT_OR_BELOW_PO",
                     "PRICE_ABOVE_PO", "PRICE_OVERCLAIM", "LATE_ON_TIME",
                     "LATE_CONFIRMED"}
    assert any(len(lines) > 1 for lines in ds.invoices.values())  # multi-SKU invoices
    assert any(v.deduction.sku for v in vs)  # line-level deductions
    assert any(len(v.lines) > 1 for v in vs)  # invoice-level on multi-SKU
    total = sum(v.deduction.amount for v in vs)
    invalid = sum(v.deduction.amount for v in vs if v.verdict == "INVALID")
    assert Decimal("0.30") <= invalid / total <= Decimal("0.50")
