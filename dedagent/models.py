"""Data model and CSV loading for the four input files."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def parse_date(value: str) -> date | None:
    value = (value or "").strip()
    return date.fromisoformat(value) if value else None


@dataclass(frozen=True)
class Deduction:
    deduction_id: str
    customer: str
    invoice_id: str
    code: str
    amount: Decimal
    deduction_date: date | None
    memo: str = ""


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    po_number: str
    customer: str
    sku: str
    invoice_date: date | None
    qty_billed: int
    unit_price: Decimal

    @property
    def total(self) -> Decimal:
        return money(self.unit_price * self.qty_billed)


@dataclass(frozen=True)
class PurchaseOrder:
    po_number: str
    customer: str
    sku: str
    qty_ordered: int
    agreed_unit_cost: Decimal
    must_arrive_by: date | None


@dataclass(frozen=True)
class POD:
    pod_id: str
    invoice_id: str
    delivered_date: date | None
    qty_signed: int
    exceptions: str
    signed_by: str


DEDUCTION_FIELDS = ["deduction_id", "customer", "invoice_id", "deduction_code",
                    "amount", "deduction_date", "memo"]
INVOICE_FIELDS = ["invoice_id", "po_number", "customer", "sku", "invoice_date",
                  "qty_billed", "unit_price", "invoice_total"]
PO_FIELDS = ["po_number", "customer", "sku", "qty_ordered", "agreed_unit_cost",
             "must_arrive_by"]
POD_FIELDS = ["pod_id", "invoice_id", "delivered_date", "qty_signed",
              "exceptions", "signed_by"]


def _rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(fh)]


def load_deductions(path: Path) -> list[Deduction]:
    return [
        Deduction(
            deduction_id=r["deduction_id"],
            customer=r["customer"],
            invoice_id=r["invoice_id"],
            code=r["deduction_code"].upper(),
            amount=money(r["amount"]),
            deduction_date=parse_date(r.get("deduction_date", "")),
            memo=r.get("memo", ""),
        )
        for r in _rows(path)
    ]


def load_invoices(path: Path) -> dict[str, Invoice]:
    return {
        r["invoice_id"]: Invoice(
            invoice_id=r["invoice_id"],
            po_number=r["po_number"],
            customer=r["customer"],
            sku=r["sku"],
            invoice_date=parse_date(r["invoice_date"]),
            qty_billed=int(r["qty_billed"]),
            unit_price=money(r["unit_price"]),
        )
        for r in _rows(path)
    }


def load_pos(path: Path) -> dict[str, PurchaseOrder]:
    return {
        r["po_number"]: PurchaseOrder(
            po_number=r["po_number"],
            customer=r["customer"],
            sku=r["sku"],
            qty_ordered=int(r["qty_ordered"]),
            agreed_unit_cost=money(r["agreed_unit_cost"]),
            must_arrive_by=parse_date(r["must_arrive_by"]),
        )
        for r in _rows(path)
    }


def load_pods(path: Path) -> dict[str, POD]:
    return {
        r["invoice_id"]: POD(
            pod_id=r["pod_id"],
            invoice_id=r["invoice_id"],
            delivered_date=parse_date(r["delivered_date"]),
            qty_signed=int(r["qty_signed"]),
            exceptions=r.get("exceptions", ""),
            signed_by=r.get("signed_by", ""),
        )
        for r in _rows(path)
    }


@dataclass
class Dataset:
    deductions: list[Deduction]
    invoices: dict[str, Invoice]
    pos: dict[str, PurchaseOrder]
    pods: dict[str, POD]

    @classmethod
    def load(cls, data_dir: Path) -> "Dataset":
        data_dir = Path(data_dir)
        return cls(
            deductions=load_deductions(data_dir / "deductions.csv"),
            invoices=load_invoices(data_dir / "invoices.csv"),
            pos=load_pos(data_dir / "purchase_orders.csv"),
            pods=load_pods(data_dir / "pods.csv"),
        )
