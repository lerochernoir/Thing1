"""Data model and CSV loading for the four input files."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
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


class InputError(Exception):
    """A problem with user-supplied input; reported without a stack trace."""


class _Row:
    """One CSV row with file/line context for error messages."""

    def __init__(self, path: Path, line: int, data: dict):
        self.path, self.line, self.data = path, line, data

    def fail(self, col: str, msg: str):
        raise InputError(f"{self.path.name} row {self.line}, column '{col}': {msg}")

    def text(self, col: str, required: bool = False) -> str:
        v = self.data.get(col, "")
        if required and not v:
            self.fail(col, "required value is blank")
        return v

    def integer(self, col: str) -> int:
        v = self.text(col, required=True)
        try:
            n = int(v)
        except ValueError:
            self.fail(col, f"expected a whole number, got '{v}'")
        if n < 0:
            self.fail(col, f"must not be negative, got {n}")
        return n

    def amount(self, col: str, positive: bool = False) -> Decimal:
        v = self.text(col, required=True)
        try:
            d = money(v)
        except (InvalidOperation, ValueError):
            self.fail(col, f"expected a dollar amount, got '{v}'")
        if d < 0 or (positive and d == 0):
            self.fail(col, f"must be {'greater than' if positive else 'at least'} 0, got {d}")
        return d

    def date(self, col: str) -> date | None:
        v = self.text(col)
        try:
            return parse_date(v)
        except ValueError:
            self.fail(col, f"expected a date like 2026-06-30, got '{v}'")


def _rows(path: Path, required: list[str]) -> list[_Row]:
    path = Path(path)
    if not path.is_file():
        raise InputError(f"missing input file: {path}")
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = [h.strip() for h in (reader.fieldnames or [])]
            missing = [c for c in required if c not in header]
            if missing:
                raise InputError(f"{path.name}: missing required column(s): {', '.join(missing)}"
                                 f" (found: {', '.join(header) or 'no header'})")
            rows = []
            for line, raw in enumerate(reader, start=2):
                data = {(k or "").strip(): (v or "").strip() for k, v in raw.items()
                        if k is not None}
                if not any(data.values()):
                    continue  # skip blank lines
                rows.append(_Row(path, line, data))
            return rows
    except UnicodeDecodeError:
        raise InputError(f"{path.name}: not a UTF-8 text CSV file") from None
    except csv.Error as e:
        raise InputError(f"{path.name}: malformed CSV ({e})") from None


def _unique(items, key, row_of, what: str) -> dict:
    out, first = {}, {}
    for item, row in zip(items, row_of):
        k = key(item)
        if k in out:
            raise InputError(f"{row.path.name} row {row.line}: duplicate {what} '{k}'"
                             f" (first seen on row {first[k]})")
        out[k], first[k] = item, row.line
    return out


def load_deductions(path: Path) -> list[Deduction]:
    rows = _rows(path, ["deduction_id", "invoice_id", "deduction_code", "amount"])
    deds = [
        Deduction(
            deduction_id=r.text("deduction_id", required=True),
            customer=r.text("customer"),
            invoice_id=r.text("invoice_id", required=True),
            code=r.text("deduction_code", required=True).upper(),
            amount=r.amount("amount", positive=True),
            deduction_date=r.date("deduction_date"),
            memo=r.text("memo"),
        )
        for r in rows
    ]
    _unique(deds, lambda d: d.deduction_id, rows, "deduction_id")
    return deds


def load_invoices(path: Path) -> dict[str, Invoice]:
    rows = _rows(path, ["invoice_id", "po_number", "qty_billed", "unit_price"])
    invs = [
        Invoice(
            invoice_id=r.text("invoice_id", required=True),
            po_number=r.text("po_number", required=True),
            customer=r.text("customer"),
            sku=r.text("sku"),
            invoice_date=r.date("invoice_date"),
            qty_billed=r.integer("qty_billed"),
            unit_price=r.amount("unit_price"),
        )
        for r in rows
    ]
    return _unique(invs, lambda i: i.invoice_id, rows, "invoice_id")


def load_pos(path: Path) -> dict[str, PurchaseOrder]:
    rows = _rows(path, ["po_number", "agreed_unit_cost", "must_arrive_by"])
    pos = [
        PurchaseOrder(
            po_number=r.text("po_number", required=True),
            customer=r.text("customer"),
            sku=r.text("sku"),
            qty_ordered=r.integer("qty_ordered") if r.text("qty_ordered") else 0,
            agreed_unit_cost=r.amount("agreed_unit_cost"),
            must_arrive_by=r.date("must_arrive_by"),
        )
        for r in rows
    ]
    return _unique(pos, lambda p: p.po_number, rows, "po_number")


def load_pods(path: Path) -> dict[str, POD]:
    rows = _rows(path, ["invoice_id", "delivered_date", "qty_signed"])
    pods = [
        POD(
            pod_id=r.text("pod_id"),
            invoice_id=r.text("invoice_id", required=True),
            delivered_date=r.date("delivered_date"),
            qty_signed=r.integer("qty_signed"),
            exceptions=r.text("exceptions"),
            signed_by=r.text("signed_by"),
        )
        for r in rows
    ]
    return _unique(pods, lambda p: p.invoice_id, rows, "POD for invoice_id")


@dataclass
class Dataset:
    deductions: list[Deduction]
    invoices: dict[str, Invoice]
    pos: dict[str, PurchaseOrder]
    pods: dict[str, POD]

    @classmethod
    def load(cls, data_dir: Path) -> "Dataset":
        data_dir = Path(data_dir)
        if not data_dir.is_dir():
            raise InputError(f"data directory not found: {data_dir}")
        return cls(
            deductions=load_deductions(data_dir / "deductions.csv"),
            invoices=load_invoices(data_dir / "invoices.csv"),
            pos=load_pos(data_dir / "purchase_orders.csv"),
            pods=load_pods(data_dir / "pods.csv"),
        )
