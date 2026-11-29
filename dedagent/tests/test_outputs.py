import csv
import json
from datetime import date
from decimal import Decimal

import pytest

from dedagent.cli import main


@pytest.fixture
def run(tmp_path):
    data, out = tmp_path / "data", tmp_path / "out"
    assert main(["demo", "--data", str(data), "--out", str(out), "--as-of", "2026-10-01",
                 "--dispute-window", "45"]) == 0

    def rows(name):
        with open(out / name) as fh:
            return list(csv.DictReader(fh))
    return out, rows


def test_summary_json_matches_verdicts(run):
    out, rows = run
    s = json.loads((out / "summary.json").read_text())
    v = rows("verdicts.csv")
    assert s["count"] == len(v) == 80
    assert Decimal(str(s["total_disputable"])) == sum(Decimal(r["disputable_amount"]) for r in v)
    assert Decimal(str(s["total_deducted"])) == sum(Decimal(r["amount"]) for r in v)
    assert s["by_verdict"]["NEEDS_REVIEW"]["count"] == s["review_queue"]
    assert s["dispute_window_days"] == 45 and s["as_of"] == "2026-10-01"
    assert s["packets"] == len(list((out / "packets").glob("*.pdf")))


def test_review_queue_lists_exact_needs(run):
    out, rows = run
    q = rows("review_queue.csv")
    review_ids = {r["deduction_id"] for r in rows("verdicts.csv")
                  if r["verdict"] == "NEEDS_REVIEW"}
    assert {r["deduction_id"] for r in q} == review_ids and q
    for r in q:
        if r["rule"] == "UNKNOWN_CODE":
            assert r["needs"] == f"rule for code {r['retailer_code']}"
        else:
            assert r["rule"] == "MISSING_DOCS"
            assert r["needs"].startswith(("invoice ", "PO ", "POD ", "must-arrive", "delivery"))
    amounts = [Decimal(r["amount"]) for r in q]
    assert amounts == sorted(amounts, reverse=True)


def test_deadline_columns(run):
    _, rows = run
    for r in rows("verdicts.csv"):
        if r["verdict"] in ("INVALID", "PARTIAL"):
            due = date.fromisoformat(r["dispute_deadline"])
            assert int(r["days_to_deadline"]) == (due - date(2026, 10, 1)).days
        else:
            assert r["dispute_deadline"] == "" and r["days_to_deadline"] == ""


def test_packet_mentions_deadline(tmp_path):
    from dedagent.models import Deduction
    from dedagent.report import deadline, write_packet
    from dedagent.rules import INVALID, Verdict
    d = Deduction("D1", "R", "I", "SHORT", Decimal("10"), date(2026, 9, 1))
    p = tmp_path / "p.pdf"
    write_packet(Verdict(d, INVALID, "X", "why", Decimal("10")), p, "S", 30, date(2026, 9, 11))
    assert p.read_bytes().startswith(b"%PDF")
    assert deadline(Verdict(d, INVALID, "X", "why"), 30, date(2026, 9, 11)) == \
        (date(2026, 10, 1), 20)
    assert deadline(Verdict(d, INVALID, "X", "why"), 5, date(2026, 9, 11))[1] == -5


@pytest.mark.parametrize("flag,val", [("--as-of", "yesterday"), ("--dispute-window", "-3")])
def test_bad_flags_exit_2(tmp_path, flag, val, capsys):
    with pytest.raises(SystemExit) as e:
        main(["run", "--data", str(tmp_path), flag, val])
    assert e.value.code == 2 and "Traceback" not in capsys.readouterr().err
