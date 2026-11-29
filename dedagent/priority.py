"""Filing priority for open disputes, from the outcome ledger.

expected recovery = disputable $ x expected recovery rate, where the rate is
recovered $ / disputed $ on resolved disputes in the most specific group that has
enough history:
    customer + rule  ->  rule  ->  customer  ->  all resolved  ->  default
Each group needs at least MIN_HISTORY resolved disputes to count.

Disputes are ranked in tiers, then by expected recovery (highest first):
    1 DUE SOON   deadline within URGENT_DAYS days
    2 OPEN       deadline further out, or unknown
    3 OVERDUE    deadline passed (still worth trying; many retailers accept late disputes)
Counts and ratios only. No AI.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from dedagent.models import money
from dedagent.rules import ZERO, Verdict

MIN_HISTORY = 5
DEFAULT_RATE = Decimal("0.50")
URGENT_DAYS = 7
TIERS = {1: "DUE SOON", 2: "OPEN", 3: "OVERDUE"}


@dataclass
class Priority:
    verdict: Verdict
    rate: Decimal
    basis: str
    expected: Decimal
    due: date | None
    days_left: int | None
    tier: int
    rank: int = 0


def _rates(verdicts: list[Verdict], ledger: dict) -> dict[tuple, tuple[Decimal, int]]:
    """(group kind, key) -> (recovery rate, resolved count) for groups with enough history."""
    disputed: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    recovered: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    count: dict[tuple, int] = defaultdict(int)
    for v in verdicts:
        o = ledger.get(v.deduction.deduction_id)
        if o is None:
            continue
        base = v.disputable_amount if v.disputable_amount > 0 else o.recovered
        if base <= 0:
            continue
        c = v.deduction.customer
        for key in (("customer+rule", c, v.rule), ("rule", v.rule), ("customer", c), ("all",)):
            disputed[key] += base
            recovered[key] += o.recovered
            count[key] += 1
    return {k: (min(recovered[k] / disputed[k], Decimal(1)), count[k])
            for k in count if count[k] >= MIN_HISTORY}


def rank(verdicts: list[Verdict], ledger: dict, window_of, as_of: date) -> list[Priority]:
    from dedagent.report import deadline
    rates = _rates(verdicts, ledger)
    out = []
    for v in verdicts:
        if v.disputable_amount <= 0 or v.deduction.deduction_id in ledger:
            continue
        c = v.deduction.customer
        for key, label in (((("customer+rule", c, v.rule)), f"{c} / {v.rule}"),
                           ((("rule", v.rule)), f"rule {v.rule}"),
                           ((("customer", c)), f"customer {c}"),
                           ((("all",)), "all resolved")):
            if key in rates:
                rate, n = rates[key]
                basis = f"{label} (n={n})"
                break
        else:
            rate, basis = DEFAULT_RATE, f"default (under {MIN_HISTORY} resolved)"
        due, left = deadline(v, window_of(v), as_of)
        tier = 3 if left is not None and left < 0 else 1 if left is not None and \
            left <= URGENT_DAYS else 2
        out.append(Priority(v, rate.quantize(Decimal("0.001")), basis,
                            money(v.disputable_amount * rate), due, left, tier))
    out.sort(key=lambda p: (p.tier, -p.expected,
                            p.days_left if p.days_left is not None else 10**6,
                            p.verdict.deduction.deduction_id))
    for i, p in enumerate(out, 1):
        p.rank = i
    return out


FIELDS = ["rank", "tier", "deduction_id", "customer", "deduction_code", "rule",
          "disputable_amount", "expected_rate", "rate_basis", "expected_recovery",
          "dispute_deadline", "days_to_deadline"]


def write_priority(ps: list[Priority], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for p in ps:
            d = p.verdict.deduction
            w.writerow(dict(rank=p.rank, tier=TIERS[p.tier], deduction_id=d.deduction_id,
                            customer=d.customer, deduction_code=d.code, rule=p.verdict.rule,
                            disputable_amount=f"{p.verdict.disputable_amount}",
                            expected_rate=f"{p.rate}", rate_basis=p.basis,
                            expected_recovery=f"{p.expected}",
                            dispute_deadline=p.due.isoformat() if p.due else "",
                            days_to_deadline="" if p.days_left is None else p.days_left))


def summarize_priority(ps: list[Priority]) -> dict:
    by_tier = {TIERS[t]: dict(count=sum(1 for p in ps if p.tier == t),
                              expected=sum((p.expected for p in ps if p.tier == t), ZERO))
               for t in TIERS}
    return {"open": len(ps), "expected_total": sum((p.expected for p in ps), ZERO),
            "by_tier": by_tier}


def format_priority(ps: list[Priority], top: int = 10) -> str:
    if not ps:
        return f"FILING PRIORITY\n{'=' * 62}\nNo open disputes.\n"
    s = summarize_priority(ps)
    L = ["FILING PRIORITY", "=" * 62,
         f"Open disputes        : {s['open']}, expected recovery ${s['expected_total']:,.2f}",
         "  " + "; ".join(f"{k} {v['count']} (${v['expected']:,.2f})"
                          for k, v in s["by_tier"].items()),
         "", f"{'#':>3} {'tier':<9}{'deduction':<11}{'customer':<20}{'rule':<21}"
             f"{'expected':>10}{'days':>6}", "-" * 80]
    for p in ps[:top]:
        d = p.verdict.deduction
        L.append(f"{p.rank:>3} {TIERS[p.tier]:<9}{d.deduction_id:<11}{d.customer[:19]:<20}"
                 f"{p.verdict.rule[:20]:<21}${p.expected:>9,.2f}"
                 f"{'' if p.days_left is None else p.days_left:>6}")
    if len(ps) > top:
        L.append(f"    ... {len(ps) - top} more in priority.csv")
    return "\n".join(L) + "\n"
