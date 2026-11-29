"""Deterministic synthetic data: deductions, invoices, purchase orders, PODs.

Retailer and supplier names are fictional.
"""
from __future__ import annotations

import csv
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


def _write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def generate(out_dir: Path, seed: int = 7, n_deductions: int = 80) -> dict[str, int]:
    rng = random.Random(seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    n_orders = max(10, int(n_deductions * 0.6))
    start = date(2026, 6, 1)
    pos, invoices, pods = [], [], []

    for i in range(n_orders):
        customer = rng.choice(RETAILERS)
        sku, base = rng.choice(SKUS)
        cost = money(Decimal(base) * Decimal(rng.uniform(0.95, 1.05)))
        qty = rng.choice([40, 60, 80, 100, 120, 150, 200, 240])
        order_date = start + timedelta(days=rng.randint(0, 120))
        mabd = order_date + timedelta(days=rng.randint(7, 14))
        po_no = f"PO-{48100 + i * 7}"
        inv_id = f"INV-{20260 + i * 3:06d}"

        # ~25% of invoices billed above PO cost (legit price deductions)
        unit_price = cost if rng.random() < 0.75 else money(cost * Decimal("1.06"))
        ship_date = mabd - timedelta(days=rng.randint(2, 6))
        pos.append(dict(po_number=po_no, customer=customer, sku=sku, qty_ordered=qty,
                        agreed_unit_cost=f"{cost}", must_arrive_by=mabd.isoformat()))
        invoices.append(dict(invoice_id=inv_id, po_number=po_no, customer=customer, sku=sku,
                             invoice_date=ship_date.isoformat(), qty_billed=qty,
                             unit_price=f"{unit_price}",
                             invoice_total=f"{money(unit_price * qty)}"))

        if rng.random() < 0.08:  # POD never received
            continue
        delivered = mabd + timedelta(days=rng.choice([-3, -2, -1, 0, 0, 1, 2, 4])
                                     if rng.random() < 0.7 else rng.randint(-4, -1))
        roll = rng.random()
        if roll < 0.70:
            signed, exc = qty, ""
        elif roll < 0.85:
            signed, exc = qty - rng.randint(2, 8), ""
        else:
            signed, exc = qty, rng.choice(EXCEPTION_NOTES)
        pods.append(dict(pod_id=f"POD-{70000 + i}", invoice_id=inv_id,
                         delivered_date=delivered.isoformat(), qty_signed=signed,
                         exceptions=exc, signed_by=rng.choice(RECEIVERS)))

    pod_by_inv = {p["invoice_id"]: p for p in pods}
    deductions: list[dict] = []
    n_dupes = max(1, n_deductions // 16)
    n_orphans = max(1, n_deductions // 25)
    n_base = n_deductions - n_dupes - n_orphans

    def ded_row(idx: int, inv: dict, code: str, amount: Decimal, memo: str) -> dict:
        d0 = date.fromisoformat(inv["invoice_date"]) + timedelta(days=rng.randint(20, 55))
        return dict(deduction_id=f"DED-{90000 + idx}", customer=inv["customer"],
                    invoice_id=inv["invoice_id"], deduction_code=code, amount=f"{money(amount)}",
                    deduction_date=d0.isoformat(), memo=memo)

    def is_late(inv):
        pod = pod_by_inv.get(inv["invoice_id"])
        po = po_by_no[inv["po_number"]]
        return pod is not None and pod["delivered_date"] > po["must_arrive_by"]

    def is_short(inv):
        pod = pod_by_inv.get(inv["invoice_id"])
        return pod is not None and (bool(pod["exceptions"])
                                    or int(pod["qty_signed"]) < int(inv["qty_billed"]))

    def is_overbilled(inv):
        return Decimal(inv["unit_price"]) > Decimal(po_by_no[inv["po_number"]]["agreed_unit_cost"])

    po_by_no = {p["po_number"]: p for p in pos}
    used: set[tuple[str, str]] = set()

    def pick(code: str, bias) -> dict:
        # Retailers aim most claims at real issues; about half the time pick an invoice
        # where the claim has support. Never reuse an invoice+code pair in the base set.
        pool = [i for i in invoices if (i["invoice_id"], code) not in used]
        if bias and rng.random() < 0.5:
            pool = [i for i in pool if bias(i)] or pool
        inv = rng.choice(pool)
        used.add((inv["invoice_id"], code))
        return inv

    for k in range(n_base):
        r = rng.random()
        code = ("SHORT" if r < 0.40 else "PRICE" if r < 0.65 else "LATE" if r < 0.90 else "OTHER")
        inv = pick(code, {"SHORT": is_short, "LATE": is_late, "PRICE": is_overbilled}.get(code))
        qty, price = int(inv["qty_billed"]), Decimal(inv["unit_price"])
        total = Decimal(inv["invoice_total"])
        if code == "SHORT":
            pod = pod_by_inv.get(inv["invoice_id"])
            cases = (qty - int(pod["qty_signed"])) if pod and int(pod["qty_signed"]) < qty \
                else rng.randint(2, 10)
            deductions.append(ded_row(k, inv, "SHORT", cases * price,
                                      f"Shortage {cases} cs at receiving"))
        elif code == "PRICE":
            deductions.append(ded_row(k, inv, "PRICE", total * Decimal("0.06"),
                                      "Price variance vs. retailer cost file"))
        elif code == "LATE":
            deductions.append(ded_row(k, inv, "LATE", total * Decimal("0.03"),
                                      "OTIF fine - 3% late delivery"))
        else:
            code = rng.choice(UNKNOWN_CODES)
            deductions.append(ded_row(k, inv, code, total * Decimal(rng.uniform(0.02, 0.10)),
                                      f"{code} chargeback"))

    idx = n_base
    for _ in range(n_orphans):  # references an invoice we have no record of
        ghost = dict(invoices[rng.randrange(len(invoices))])
        ghost["invoice_id"] = f"INV-{99000 + idx:06d}"
        deductions.append(ded_row(idx, ghost, rng.choice(["SHORT", "PRICE", "LATE"]),
                                  Decimal(rng.randint(150, 900)), "Retailer-originated claim"))
        idx += 1
    for _ in range(n_dupes):  # retailer re-takes an earlier deduction
        orig = dict(rng.choice(deductions[:n_base]))
        orig["deduction_id"] = f"DED-{90000 + idx}"
        orig["deduction_date"] = (date.fromisoformat(orig["deduction_date"])
                                  + timedelta(days=rng.randint(14, 40))).isoformat()
        deductions.append(orig)
        idx += 1

    rng.shuffle(deductions)
    # Keep originals before their duplicates so "first seen" is the original.
    order = {d["deduction_id"]: i for i, d in enumerate(deductions)}
    deductions.sort(key=lambda d: (d["deduction_date"], order[d["deduction_id"]]))

    _write(out_dir / "deductions.csv", DEDUCTION_FIELDS, deductions)
    _write(out_dir / "invoices.csv", INVOICE_FIELDS, invoices)
    _write(out_dir / "purchase_orders.csv", PO_FIELDS, pos)
    _write(out_dir / "pods.csv", POD_FIELDS, pods)
    return {"deductions": len(deductions), "invoices": len(invoices),
            "purchase_orders": len(pos), "pods": len(pods)}
