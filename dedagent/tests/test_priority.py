import csv
from datetime import date, timedelta
from decimal import Decimal

from dedagent.models import Deduction
from dedagent.outcomes import Outcome
from dedagent.priority import DEFAULT_RATE, MIN_HISTORY, rank
from dedagent.rules import INVALID, Verdict
from dedagent.cli import main

AS_OF = date(2026, 10, 1)


def v(did, customer="R", rule="SHORT_POD_CLEAN", amount="100.00", days_ago=10):
    d = Deduction(did, customer, "I", "SHORT", Decimal(amount), AS_OF - timedelta(days=days_ago))
    return Verdict(d, INVALID, rule, "", Decimal(amount))


def won(did, amount="100.00"):
    return Outcome(did, "won", Decimal(amount), AS_OF, "")


def lost(did):
    return Outcome(did, "lost", Decimal("0"), AS_OF, "")


def test_default_rate_without_history():
    [p] = rank([v("A")], {}, lambda _: 30, AS_OF)
    assert p.rate == DEFAULT_RATE and p.basis.startswith("default")
    assert p.expected == Decimal("50.00")


def test_most_specific_group_with_enough_history_wins():
    hist = [v(f"H{i}", customer="Tough", rule="R1") for i in range(MIN_HISTORY)]
    hist += [v(f"G{i}", customer="Easy", rule="R1") for i in range(MIN_HISTORY)]
    ledger = {h.deduction.deduction_id: lost(h.deduction.deduction_id) for h in hist[:MIN_HISTORY]}
    ledger.update({h.deduction.deduction_id: won(h.deduction.deduction_id)
                   for h in hist[MIN_HISTORY:]})
    open_ = [v("T", customer="Tough", rule="R1"), v("E", customer="Easy", rule="R1"),
             v("N", customer="New", rule="R1"), v("X", customer="New", rule="R9")]
    ps = {p.verdict.deduction.deduction_id: p
          for p in rank(hist + open_, ledger, lambda _: 30, AS_OF)}
    assert set(ps) == {"T", "E", "N", "X"}  # resolved ones are not re-ranked
    assert ps["T"].rate == 0 and ps["T"].basis.startswith("Tough / R1")
    assert ps["E"].rate == 1 and ps["E"].basis.startswith("Easy / R1")
    assert ps["N"].rate == Decimal("0.5") and ps["N"].basis.startswith("rule R1")
    assert ps["X"].basis.startswith("all resolved")  # no R9 or New history


def test_tiers_then_expected_value():
    vs = [v("OVER", amount="900", days_ago=40), v("SOON", amount="10", days_ago=25),
          v("OPEN_BIG", amount="500", days_ago=5), v("OPEN_SMALL", amount="50", days_ago=5)]
    ps = rank(vs, {}, lambda _: 30, AS_OF)
    assert [p.verdict.deduction.deduction_id for p in ps] == \
        ["SOON", "OPEN_BIG", "OPEN_SMALL", "OVER"]
    assert [p.tier for p in ps] == [1, 2, 2, 3]
    assert [p.rank for p in ps] == [1, 2, 3, 4]


def test_profile_window_feeds_tier():
    [p] = rank([v("A", days_ago=10)], {}, lambda _: 15, AS_OF)  # due in 5 days
    assert (p.days_left, p.tier) == (5, 1)


def test_run_writes_priority_for_open_disputes_only(tmp_path):
    out = tmp_path / "out"
    assert main(["demo", "--data", str(tmp_path / "data"), "--out", str(out),
                 "--as-of", "2026-11-29"]) == 0
    rows = list(csv.DictReader(open(out / "priority.csv")))
    verdicts = {r["deduction_id"]: r for r in csv.DictReader(open(out / "verdicts.csv"))}
    open_ids = {i for i, r in verdicts.items()
                if Decimal(r["disputable_amount"]) > 0 and not r["outcome"]}
    assert {r["deduction_id"] for r in rows} == open_ids and rows
    assert [int(r["rank"]) for r in rows] == list(range(1, len(rows) + 1))
    for r in rows:
        assert Decimal(r["expected_recovery"]) <= Decimal(r["disputable_amount"])
    assert "FILING PRIORITY" in (out / "summary.txt").read_text()
