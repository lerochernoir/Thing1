"""Dispute outcome ledger and recovery stats.

The ledger is <data>/outcomes.csv, append-only: one row per recorded result.
When a deduction has several rows, the latest one wins, so corrections are new
rows and history is kept. Outcomes:
  won      retailer repaid the disputed amount (default: the rule's disputable $)
  partial  retailer repaid part of it (--amount required)
  lost     retailer upheld the deduction ($0 recovered)

Stats join outcomes to the current verdicts by deduction_id and report win rate
and recovered $ by retailer, code and rule. No AI: counts and sums.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from dedagent.models import InputError, _rows, money
from dedagent.rules import ZERO, Verdict

LEDGER = "outcomes.csv"
FIELDS = ["deduction_id", "outcome", "recovered_amount", "recorded_on", "note"]
OUTCOMES = ("won", "partial", "lost")


@dataclass(frozen=True)
class Outcome:
    deduction_id: str
    outcome: str
    recovered: Decimal
    recorded_on: date | None
    note: str = ""


def load_ledger(data_dir: Path) -> dict[str, Outcome]:
    """Latest outcome per deduction_id; {} when no ledger exists yet."""
    path = Path(data_dir) / LEDGER
    if not path.exists():
        return {}
    latest: dict[str, Outcome] = {}
    for r in _rows(path, ["deduction_id", "outcome", "recovered_amount"]):
        outcome = r.text("outcome", required=True).lower()
        if outcome not in OUTCOMES:
            r.fail("outcome", f"must be one of {', '.join(OUTCOMES)}, got '{outcome}'")
        latest[r.text("deduction_id", required=True)] = Outcome(
            r.text("deduction_id"), outcome, r.amount("recovered_amount"),
            r.date("recorded_on"), r.text("note"))
    return latest


def resolve_amount(outcome: str, amount: Decimal | None, verdict: Verdict | None) -> Decimal:
    """Recovered $ for a new record, with outcome-specific checks."""
    if outcome == "lost":
        if amount not in (None, ZERO):
            raise InputError("a 'lost' outcome recovers $0; drop --amount")
        return ZERO
    if outcome == "partial":
        if amount is None or amount <= 0:
            raise InputError("a 'partial' outcome needs --amount greater than 0")
        if verdict is not None:
            cap = verdict.disputable_amount if verdict.disputable_amount > 0 \
                else verdict.deduction.amount
            if amount >= cap:
                raise InputError(f"--amount ${amount} is not partial: the disputed amount for "
                                 f"{verdict.deduction.deduction_id} is ${cap}; record 'won'")
        return money(amount)
    # won
    if amount is not None:
        return money(amount)
    if verdict is None or verdict.disputable_amount <= 0:
        raise InputError("'won' needs --amount here: the rules found nothing disputable "
                         "for this deduction, so there is no default")
    return verdict.disputable_amount


def append(data_dir: Path, rows: list[Outcome]) -> Path:
    path = Path(data_dir) / LEDGER
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for o in rows:
            w.writerow(dict(deduction_id=o.deduction_id, outcome=o.outcome,
                            recovered_amount=f"{o.recovered}",
                            recorded_on=o.recorded_on.isoformat() if o.recorded_on else "",
                            note=o.note))
    return path


def record(data_dir: Path, verdicts: list[Verdict], deduction_id: str, outcome: str,
           amount: Decimal | None = None, on: date | None = None, note: str = "") -> Outcome:
    outcome = outcome.lower()
    if outcome not in OUTCOMES:
        raise InputError(f"outcome must be one of {', '.join(OUTCOMES)}, got '{outcome}'")
    by_id = {v.deduction.deduction_id: v for v in verdicts}
    if deduction_id not in by_id:
        raise InputError(f"unknown deduction_id '{deduction_id}' (not in deductions.csv)")
    o = Outcome(deduction_id, outcome, resolve_amount(outcome, amount, by_id[deduction_id]),
                on or date.today(), note)
    append(data_dir, [o])
    return o


def import_file(data_dir: Path, verdicts: list[Verdict], path: Path) -> list[Outcome]:
    """Bulk import: CSV with deduction_id, outcome, [recovered_amount], [recorded_on], [note].
    All rows are validated before any are written."""
    by_id = {v.deduction.deduction_id: v for v in verdicts}
    rows = []
    for r in _rows(Path(path), ["deduction_id", "outcome"]):
        did = r.text("deduction_id", required=True)
        if did not in by_id:
            r.fail("deduction_id", f"unknown deduction_id '{did}'")
        outcome = r.text("outcome", required=True).lower()
        if outcome not in OUTCOMES:
            r.fail("outcome", f"must be one of {', '.join(OUTCOMES)}, got '{outcome}'")
        amount = r.amount("recovered_amount") if r.text("recovered_amount") else None
        try:
            rec = resolve_amount(outcome, amount, by_id[did])
        except InputError as e:
            r.fail("recovered_amount", str(e))
        rows.append(Outcome(did, outcome, rec, r.date("recorded_on") or date.today(),
                            r.text("note")))
    append(data_dir, rows)
    return rows


def _bucket():
    return {"resolved": 0, "won": 0, "partial": 0, "lost": 0,
            "disputed": ZERO, "recovered": ZERO}


def stats(verdicts: list[Verdict], ledger: dict[str, Outcome]) -> dict:
    """Win rate and recovery by retailer, code and rule, plus totals and open disputes."""
    groups = {"by_customer": defaultdict(_bucket), "by_code": defaultdict(_bucket),
              "by_rule": defaultdict(_bucket), "by_customer_code": defaultdict(_bucket)}
    total = _bucket()
    open_disputes, open_amount = 0, ZERO
    for v in verdicts:
        o = ledger.get(v.deduction.deduction_id)
        if o is None:
            if v.disputable_amount > 0:
                open_disputes += 1
                open_amount += v.disputable_amount
            continue
        d = v.deduction
        disputed = v.disputable_amount if v.disputable_amount > 0 else o.recovered
        keys = {"by_customer": d.customer or "-", "by_code": d.code, "by_rule": v.rule,
                "by_customer_code": f"{d.customer or '-'} / {d.code}"}
        for b in [total] + [groups[g][k] for g, k in keys.items()]:
            b["resolved"] += 1
            b[o.outcome] += 1
            b["disputed"] += disputed
            b["recovered"] += o.recovered

    def finish(b):
        b["win_rate"] = (Decimal(b["won"] + b["partial"]) / b["resolved"] * 100
                         ).quantize(Decimal("0.1")) if b["resolved"] else None
        b["recovery_rate"] = (b["recovered"] / b["disputed"] * 100).quantize(Decimal("0.1")) \
            if b["disputed"] else None
        return b

    out = {"total": finish(total), "open_disputes": open_disputes, "open_amount": open_amount}
    for g, d in groups.items():
        out[g] = {k: finish(b) for k, b in sorted(d.items(), key=lambda kv: -kv[1]["recovered"])}
    return out


def _pct(x) -> str:
    return "  -  " if x is None else f"{x:>5}%"


def format_stats(s: dict) -> str:
    t = s["total"]
    if not t["resolved"]:
        return (f"DISPUTE OUTCOMES\n{'=' * 62}\nNo outcomes recorded yet "
                f"({s['open_disputes']} open dispute(s), ${s['open_amount']:,.2f}). "
                f"Record results with: dedagent record <deduction_id> won|partial|lost\n")
    L = ["DISPUTE OUTCOMES", "=" * 62,
         f"Resolved             : {t['resolved']}  (won {t['won']}, partial {t['partial']}, "
         f"lost {t['lost']})",
         f"Win rate             : {_pct(t['win_rate']).strip()}",
         f"$ disputed (resolved): ${t['disputed']:>12,.2f}",
         f"$ recovered          : ${t['recovered']:>12,.2f}  ({_pct(t['recovery_rate']).strip()})",
         f"Still open           : {s['open_disputes']} dispute(s), ${s['open_amount']:,.2f}"]
    for title, key in (("By customer", "by_customer"), ("By code", "by_code"),
                       ("By rule", "by_rule")):
        L += ["", f"{title:<26}{'n':>4}{'win':>8}{'disputed':>14}{'recovered':>14}", "-" * 66]
        for k, b in s[key].items():
            L.append(f"  {k[:24]:<24}{b['resolved']:>4} {_pct(b['win_rate'])}"
                     f" ${b['disputed']:>12,.2f} ${b['recovered']:>12,.2f}")
    return "\n".join(L) + "\n"


STATS_FIELDS = ["customer", "code", "resolved", "won", "partial", "lost", "win_rate_pct",
                "disputed", "recovered", "recovery_rate_pct"]


def write_stats_csv(s: dict, path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=STATS_FIELDS)
        w.writeheader()
        for key, b in s["by_customer_code"].items():
            customer, code = key.rsplit(" / ", 1)
            w.writerow(dict(customer=customer, code=code, resolved=b["resolved"], won=b["won"],
                            partial=b["partial"], lost=b["lost"],
                            win_rate_pct="" if b["win_rate"] is None else b["win_rate"],
                            disputed=f"{b['disputed']}", recovered=f"{b['recovered']}",
                            recovery_rate_pct="" if b["recovery_rate"] is None
                            else b["recovery_rate"]))
