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
    assert verdicts == {"INVALID", "VALID", "NEEDS_REVIEW"}

    invalid = [r for r in rows if r["verdict"] == "INVALID"]
    pdfs = sorted(p.name for p in (out / "packets").glob("*.pdf"))
    assert pdfs == sorted(f"dispute_{r['deduction_id']}.pdf" for r in invalid)
    assert all((out / "packets" / p).read_bytes().startswith(b"%PDF") for p in pdfs)

    # Disputable $ == sum of INVALID deduction amounts; non-INVALID contribute 0.
    disputable = sum(Decimal(r["disputable_amount"]) for r in rows)
    assert disputable == sum(Decimal(r["amount"]) for r in invalid)
    summary = (out / "summary.txt").read_text()
    assert f"{disputable:,.2f}" in summary
    assert any(r["rule"] == "DUPLICATE" for r in rows)
