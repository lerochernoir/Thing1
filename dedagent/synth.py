"""Deterministic synthetic data: deductions, invoices, purchase orders, PODs.

Retailer and supplier names are fictional.
"""
from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from dedagent.models import (DEDUCTION_FIELDS, INVOICE_FIELDS, PO_FIELDS,
                             POD_FIELDS, money)

RETAILERS = ["Northgate Grocers", "Prairie Fresh Markets", "Harborview Foods",
             "Summit Natural Co-op", "BlueRiver Supermarkets", "Keystone Wholesale Club"]
SKUS = [  # sku, base case cost
    ("GRN-ALM-12", "18.40"), ("GRN-OAT-16", "22.75"), ("SNK-PTC-06", "14.20"),
    ("BEV-CLD-24", "31.90"), ("BEV-KMB-12", "27.60"), ("SAU-HOT-12", "19.85"),
    ("SNK-JRK-10", "36.50"), ("BAK-GFB-08", "24.10"),
]
UNKNOWN_CODES = ["PROMO", "MDF", "SPOIL", "COMPLIANCE"]
RECEIVERS = ["J. Alvarez", "T. Nguyen", "M. Okafor", "R. Patel", "S. Kim", "D. Brooks"]
EXCEPTION_NOTES = ["2 cs crushed", "1 pallet wrapped damaged", "short 3 cs per receiver",
                   "wet cartons - 4 cs refused"]


# Fictional retailer profiles shipped with the demo data. Two retailers use their own
# deduction codes, which only their profile maps to SHORT/PRICE/LATE.
PROFILES = [
    {"name": "Keystone Wholesale Club", "aliases": ["Keystone", "KWC"],
     "dispute_window_days": 21, "contact": "Deductions <deductions@keystone.example>",
     "codes": {"S01": "SHORT", "P10": "PRICE", "OT1": "LATE"}},
    {"name": "Harborview Foods", "dispute_window_days": 45,
     "contact": "ap-disputes@harborview.example",
     "codes": {"SHRT": "SHORT", "PRC": "PRICE", "OTIF": "LATE"}},
    {"name": "Northgate Grocers", "dispute_window_days": 30,
     "contact": "vendor.claims@northgate.example"},
    {"name": "BlueRiver Supermarkets", "aliases": ["Blue River"], "dispute_window_days": 60,
     "contact": "deductions@blueriver.example"},
    {"name": "Prairie Fresh Markets", "dispute_window_days": 30,
     "contact": "ap@prairiefresh.example"},
    {"name": "Summit Natural Co-op", "aliases": ["Summit Co-op"], "dispute_window_days": 30},
]
RETAILER_CODES = {p["name"]: {v: k for k, v in p.get("codes", {}).items()} for p in PROFILES}


def _write_profiles(out_dir: Path) -> None:
    folder = Path(out_dir) / "profiles"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.json"):
        old.unlink()
    for p in PROFILES:
        slug = p["name"].lower().replace(" ", "_").replace("-", "_")
        (folder / f"{slug}.json").write_text(json.dumps(p, indent=2) + "\n", encoding="utf-8")


def _write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def generate(out_dir: Path, seed: int = 7, n_deductions: int = 80) -> dict[str, int]:
    """Write the four input CSVs. ~30% of orders are multi-SKU (2-3 lines). Retailers
    aim about half their claims at real issues, sometimes over-claiming shortages."""
    rng = random.Random(seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    n_orders = max(10, int(n_deductions * 0.6))
    start = date(2026, 6, 1)
    pos, invoices, pods = [], [], []
    orders = []  # each: {"customer", "invoice_id", "invoice_date", "lines": [(inv, po, pod)]}

    for i in range(n_orders):
        customer = rng.choice(RETAILERS)
        n_lines = 1 if rng.random() < 0.7 else rng.choice([2, 3])
        skus = rng.sample(SKUS, n_lines)
        order_date = start + timedelta(days=rng.randint(0, 120))
        mabd = order_date + timedelta(days=rng.randint(7, 14))
        ship_date = mabd - timedelta(days=rng.randint(2, 6))
        po_no = f"PO-{48100 + i * 7}"
        inv_id = f"INV-{20260 + i * 3:06d}"
        has_pod = rng.random() >= 0.08  # POD never received
        delivered = mabd + timedelta(days=rng.choice([-3, -2, -1, 0, 0, 1, 2, 4])
                                     if rng.random() < 0.7 else rng.randint(-4, -1))
        receiver = rng.choice(RECEIVERS)
        lines = []
        for sku, base in skus:
            cost = money(Decimal(base) * Decimal(rng.uniform(0.95, 1.05)))
            qty = rng.choice([40, 60, 80, 100, 120, 150, 200, 240])
            # ~25% of lines billed above PO cost (legit price deductions)
            unit_price = cost if rng.random() < 0.75 else money(cost * Decimal("1.06"))
            po = dict(po_number=po_no, customer=customer, sku=sku, qty_ordered=qty,
                      agreed_unit_cost=f"{cost}", must_arrive_by=mabd.isoformat())
            inv = dict(invoice_id=inv_id, po_number=po_no, customer=customer, sku=sku,
                       invoice_date=ship_date.isoformat(), qty_billed=qty,
                       unit_price=f"{unit_price}", invoice_total=f"{money(unit_price * qty)}")
            pod = None
            if has_pod:
                roll = rng.random()
                if roll < 0.70:
                    signed, exc = qty, ""
                elif roll < 0.85:
                    signed, exc = qty - rng.randint(2, 8), ""
                else:
                    signed, exc = qty, rng.choice(EXCEPTION_NOTES)
                pod = dict(pod_id=f"POD-{70000 + i}", invoice_id=inv_id, sku=sku,
                           delivered_date=delivered.isoformat(), qty_signed=signed,
                           exceptions=exc, signed_by=receiver)
                pods.append(pod)
            pos.append(po)
            invoices.append(inv)
            lines.append((inv, po, pod))
        orders.append(dict(customer=customer, invoice_id=inv_id,
                           invoice_date=ship_date.isoformat(), lines=lines))

    # Facts about a set of lines, used to aim claims at real issues.
    def short_qty(ln):
        inv, _, pod = ln
        return int(inv["qty_billed"]) - int(pod["qty_signed"]) if pod else 0

    def is_short(lns):
        return all(ln[2] for ln in lns) and any(short_qty(ln) > 0 or ln[2]["exceptions"]
                                                for ln in lns)

    def is_late(lns):
        return all(ln[2] for ln in lns) and any(
            ln[2]["delivered_date"] > ln[1]["must_arrive_by"] for ln in lns)

    def is_overbilled(lns):
        return any(Decimal(ln[0]["unit_price"]) > Decimal(ln[1]["agreed_unit_cost"])
                   for ln in lns)

    deductions: list[dict] = []
    n_dupes = max(1, n_deductions // 16)
    n_orphans = max(1, n_deductions // 25)
    n_base = n_deductions - n_dupes - n_orphans
    used: set[tuple[str, str, str]] = set()

    def ded_row(idx, order, sku, code, amount, memo):
        d0 = date.fromisoformat(order["invoice_date"]) + timedelta(days=rng.randint(20, 55))
        code = RETAILER_CODES.get(order["customer"], {}).get(code, code)  # retailer's own codes
        return dict(deduction_id=f"DED-{90000 + idx}", customer=order["customer"],
                    invoice_id=order["invoice_id"], sku=sku, deduction_code=code,
                    amount=f"{money(amount)}", deduction_date=d0.isoformat(), memo=memo)

    def scopes():
        for o in orders:
            yield o, "", o["lines"]  # invoice-level
            if len(o["lines"]) > 1:
                for ln in o["lines"]:
                    yield o, ln[0]["sku"], [ln]  # line-level

    all_scopes = list(scopes())

    def pick(code, bias):
        pool = [sc for sc in all_scopes if (sc[0]["invoice_id"], sc[1], code) not in used]
        if bias and rng.random() < 0.5:
            pool = [sc for sc in pool if bias(sc[2])] or pool
        sc = rng.choice(pool)
        used.add((sc[0]["invoice_id"], sc[1], code))
        return sc

    for k in range(n_base):
        r = rng.random()
        code = ("SHORT" if r < 0.40 else "PRICE" if r < 0.65 else "LATE" if r < 0.90 else "OTHER")
        order, sku, lns = pick(code, {"SHORT": is_short, "LATE": is_late,
                                      "PRICE": is_overbilled}.get(code))
        total = sum(Decimal(ln[0]["invoice_total"]) for ln in lns)
        if code == "SHORT":
            documented = sum(short_qty(ln) * Decimal(ln[0]["unit_price"]) for ln in lns
                             if short_qty(ln) > 0)
            if documented and rng.random() < 0.4:  # over-claim: inflate the shortage
                amount = documented * Decimal(rng.choice(["1.25", "1.4", "1.6", "2.0"]))
                memo = "Shortage per retailer receiving count"
            elif documented:
                amount = documented
                memo = "Shortage at receiving"
            else:
                ln = rng.choice(lns)
                cases = rng.randint(2, 10)
                amount = cases * Decimal(ln[0]["unit_price"])
                memo = f"Shortage {cases} cs at receiving"
            deductions.append(ded_row(k, order, sku, "SHORT", amount, memo))
        elif code == "PRICE":
            overcharge = sum((Decimal(ln[0]["unit_price"]) - Decimal(ln[1]["agreed_unit_cost"]))
                             * int(ln[0]["qty_billed"]) for ln in lns
                             if Decimal(ln[0]["unit_price"]) > Decimal(ln[1]["agreed_unit_cost"]))
            if overcharge and rng.random() < 0.4:  # over-claim: retailer cost file is stale
                amount = overcharge * Decimal(rng.choice(["1.3", "1.5", "2.0"]))
            elif overcharge:
                amount = overcharge
            else:
                amount = total * Decimal("0.06")
            deductions.append(ded_row(k, order, sku, "PRICE", amount,
                                      "Price variance vs. retailer cost file"))
        elif code == "LATE":
            deductions.append(ded_row(k, order, sku, "LATE", total * Decimal("0.03"),
                                      "OTIF fine - 3% late delivery"))
        else:
            other = rng.choice(UNKNOWN_CODES)
            deductions.append(ded_row(k, order, sku, other,
                                      total * Decimal(rng.uniform(0.02, 0.10)),
                                      f"{other} chargeback"))

    idx = n_base
    for _ in range(n_orphans):  # references an invoice we have no record of
        ghost = dict(rng.choice(orders))
        ghost["invoice_id"] = f"INV-{99000 + idx:06d}"
        deductions.append(ded_row(idx, ghost, "", rng.choice(["SHORT", "PRICE", "LATE"]),
                                  Decimal(rng.randint(150, 900)), "Retailer-originated claim"))
        idx += 1
    for _ in range(n_dupes):  # retailer re-takes an earlier deduction
        orig = dict(rng.choice(deductions[:n_base]))
        orig["deduction_id"] = f"DED-{90000 + idx}"
        orig["deduction_date"] = (date.fromisoformat(orig["deduction_date"])
                                  + timedelta(days=rng.randint(14, 40))).isoformat()
        deductions.append(orig)
        idx += 1

    # Chronological, originals before their re-takes.
    order_ix = {d["deduction_id"]: i for i, d in enumerate(deductions)}
    deductions.sort(key=lambda d: (d["deduction_date"], order_ix[d["deduction_id"]]))

    _write(out_dir / "deductions.csv", DEDUCTION_FIELDS, deductions)
    _write(out_dir / "invoices.csv", INVOICE_FIELDS, invoices)
    _write(out_dir / "purchase_orders.csv", PO_FIELDS, pos)
    _write(out_dir / "pods.csv", POD_FIELDS, pods)
    _write_profiles(out_dir)
    n_outcomes = _simulate_outcomes(out_dir, rng)
    return {"deductions": len(deductions), "invoices": len(orders),
            "invoice_lines": len(invoices), "purchase_order_lines": len(pos),
            "pod_lines": len(pods), "profiles": len(PROFILES), "outcomes": n_outcomes}


# Simulated retailer behaviour for the demo ledger. Clean-evidence disputes win more
# often; some retailers push back harder. Illustrative numbers, not market data.
WIN_PROB_BY_RULE = {"DUPLICATE": 0.95, "SHORT_POD_CLEAN": 0.80, "LATE_ON_TIME": 0.65,
                    "PRICE_AT_OR_BELOW_PO": 0.70, "SHORT_OVERCLAIM": 0.55,
                    "PRICE_OVERCLAIM": 0.50}
RETAILER_TOUGHNESS = {"Keystone Wholesale Club": -0.25, "BlueRiver Supermarkets": -0.10,
                      "Summit Natural Co-op": 0.10}


def _simulate_outcomes(out_dir: Path, rng: random.Random) -> int:
    """Resolve about 55% of disputable deductions with a seeded, rule-driven win chance."""
    from dedagent.models import Dataset
    from dedagent.outcomes import LEDGER, Outcome, append
    from dedagent.profiles import load_profiles
    from dedagent.rules import evaluate
    ledger = Path(out_dir) / LEDGER
    if ledger.exists():
        ledger.unlink()
    rows = []
    for v in evaluate(Dataset.load(out_dir), profiles=load_profiles(Path(out_dir) / "profiles")):
        if v.disputable_amount <= 0 or rng.random() >= 0.55:
            continue
        p_win = WIN_PROB_BY_RULE.get(v.rule, 0.5) + RETAILER_TOUGHNESS.get(v.deduction.customer, 0)
        roll = rng.random()
        if roll < p_win:
            outcome, rec = "won", v.disputable_amount
        elif roll < p_win + (1 - p_win) / 2:
            outcome = "partial"
            rec = money(v.disputable_amount * Decimal(rng.choice(["0.3", "0.5", "0.7"])))
        else:
            outcome, rec = "lost", Decimal("0.00")
        on = v.deduction.deduction_date + timedelta(days=rng.randint(20, 60))
        rows.append(Outcome(v.deduction.deduction_id, outcome, rec, on, "simulated"))
    if rows:
        append(out_dir, rows)
    return len(rows)
