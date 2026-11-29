import csv
import json
from decimal import Decimal

import pytest

from dedagent import outcomes
from dedagent.cli import main
from dedagent.models import Dataset, InputError
from dedagent.rules import evaluate
from dedagent.synth import generate


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    generate(d, seed=7, n_deductions=80)
    (d / outcomes.LEDGER).unlink()  # start from an empty ledger
    vs = evaluate(Dataset.load(d))
    disputed = [v for v in vs if v.disputable_amount > 0]
    undisputed = [v for v in vs if v.disputable_amount == 0]
    return d, vs, disputed, undisputed


def test_record_defaults_and_validation(data):
    d, vs, disputed, undisputed = data
    a, b, c = disputed[:3]
    assert outcomes.record(d, vs, a.deduction.deduction_id, "won").recovered == a.disputable_amount
    half = (b.disputable_amount / 2).quantize(Decimal("0.01"))
    assert outcomes.record(d, vs, b.deduction.deduction_id, "partial", half).recovered == half
    assert outcomes.record(d, vs, c.deduction.deduction_id, "lost").recovered == 0
    with pytest.raises(InputError, match="unknown deduction_id"):
        outcomes.record(d, vs, "NOPE", "won")
    with pytest.raises(InputError, match="needs --amount"):
        outcomes.record(d, vs, a.deduction.deduction_id, "partial")
    with pytest.raises(InputError, match="record 'won'"):
        outcomes.record(d, vs, a.deduction.deduction_id, "partial", a.disputable_amount)
    with pytest.raises(InputError, match="recovers \\$0"):
        outcomes.record(d, vs, a.deduction.deduction_id, "lost", Decimal("5"))
    with pytest.raises(InputError, match="no default"):  # nothing disputable -> must give $
        outcomes.record(d, vs, undisputed[0].deduction.deduction_id, "won")


def test_latest_record_wins_and_history_kept(data):
    d, vs, disputed, _ = data
    did = disputed[0].deduction.deduction_id
    outcomes.record(d, vs, did, "lost")
    outcomes.record(d, vs, did, "won", note="retailer reversed on appeal")
    assert outcomes.load_ledger(d)[did].outcome == "won"
    assert len((d / outcomes.LEDGER).read_text().splitlines()) == 3  # header + 2 rows


def test_stats_math(data):
    d, vs, disputed, _ = data
    a, b, c = disputed[:3]
    outcomes.record(d, vs, a.deduction.deduction_id, "won")
    outcomes.record(d, vs, b.deduction.deduction_id, "partial", Decimal("1.00"))
    outcomes.record(d, vs, c.deduction.deduction_id, "lost")
    s = outcomes.stats(vs, outcomes.load_ledger(d))
    t = s["total"]
    assert (t["resolved"], t["won"], t["partial"], t["lost"]) == (3, 1, 1, 1)
    assert t["win_rate"] == Decimal("66.7")  # won + partial count as wins
    assert t["disputed"] == a.disputable_amount + b.disputable_amount + c.disputable_amount
    assert t["recovered"] == a.disputable_amount + Decimal("1.00")
    assert s["open_disputes"] == len(disputed) - 3
    assert sum(b["resolved"] for b in s["by_customer"].values()) == 3
    assert sum(b["resolved"] for b in s["by_customer_code"].values()) == 3


def test_bulk_import_is_all_or_nothing(data, tmp_path):
    d, vs, disputed, _ = data
    good = disputed[0].deduction.deduction_id
    f = tmp_path / "results.csv"
    f.write_text(f"Deduction ID,Outcome,Recovered Amount\n{good},WON,\nBAD-1,won,10\n")
    with pytest.raises(InputError, match="results.csv row 3.*unknown deduction_id 'BAD-1'"):
        outcomes.import_file(d, vs, f)
    assert not (d / outcomes.LEDGER).exists()  # nothing written
    f.write_text(f"deduction_id,outcome,recovered_amount\n{good},won,\n")
    assert len(outcomes.import_file(d, vs, f)) == 1


def test_run_joins_ledger_and_skips_emails_for_resolved(data, tmp_path, capsys):
    d, vs, disputed, _ = data
    did = disputed[0].deduction.deduction_id
    assert main(["record", "--data", str(d), did, "partial", "--amount", "$1.00",
                 "--note", "check 4411"]) == 0
    out = tmp_path / "out"
    assert main(["run", "--data", str(d), "--out", str(out)]) == 0
    assert "Resolved             : 1" in capsys.readouterr().out
    rows = {r["deduction_id"]: r for r in csv.DictReader(open(out / "verdicts.csv"))}
    assert (rows[did]["outcome"], rows[did]["recovered_amount"]) == ("partial", "1.00")
    assert (out / "packets" / f"dispute_{did}.pdf").exists()  # packet kept as evidence
    assert not (out / "emails" / f"dispute_{did}.eml").exists()  # no re-send
    s = json.loads((out / "summary.json").read_text())
    assert s["outcomes"]["total"]["recovered"] == 1.0
    stats_rows = list(csv.DictReader(open(out / "outcome_stats.csv")))
    assert len(stats_rows) == 1 and stats_rows[0]["recovered"] == "1.00"


def test_cli_record_errors(data, capsys):
    d, _, disputed, _ = data
    assert main(["record", "--data", str(d)]) == 2
    assert main(["record", "--data", str(d), disputed[0].deduction.deduction_id, "partial",
                 "--amount", "lots"]) == 2
    assert "expected a dollar amount" in capsys.readouterr().err


def test_stats_command_with_empty_ledger(data, capsys):
    d, *_ = data
    assert main(["stats", "--data", str(d)]) == 0
    assert "No outcomes recorded yet" in capsys.readouterr().out


def test_seed7_simulated_ledger(tmp_path):
    generate(tmp_path, seed=7, n_deductions=80)
    ledger = outcomes.load_ledger(tmp_path)
    s = outcomes.stats(evaluate(Dataset.load(tmp_path)), ledger)
    assert s["total"]["resolved"] == len(ledger) > 0
    assert {o.outcome for o in ledger.values()} == {"won", "partial", "lost"}
