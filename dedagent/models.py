"""Data model and CSV loading for the four input files."""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y")


def parse_date(value: str) -> date | None:
    """Accepts YYYY-MM-DD, MM/DD/YYYY, M/D/YY, YYYY/MM/DD, MM-DD-YYYY."""
    value = (value or "").strip()
    if not value:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognized date '{value}'")


def parse_amount(value: str) -> Decimal:
    """Accepts 1234.5, $1,234.50, -$12, (12.00) accounting negatives."""
    v = (value or "").strip().replace(",", "").replace("$", "").replace(" ", "")
    neg = v.startswith("(") and v.endswith(")")
    if neg:
        v = v[1:-1]
    d = money(v)
    return -d if neg else d


def norm_header(h: str) -> str:
    """'  Invoice ID ' / 'Invoice-Id' / 'INVOICE_ID' -> 'invoice_id'."""
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


@dataclass(frozen=True)
class Deduction:
    deduction_id: str
    customer: str
    invoice_id: str
    code: str
    amount: Decimal
    deduction_date: date | None
    memo: str = ""
    sku: str = ""  # optional: deduction against one line of a multi-SKU invoice
    retailer_code: str = ""  # code as the retailer sent it, when remapped via --codes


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
    sku: str = ""


DEDUCTION_FIELDS = ["deduction_id", "customer", "invoice_id", "sku", "deduction_code",
                    "amount", "deduction_date", "memo"]
INVOICE_FIELDS = ["invoice_id", "po_number", "customer", "sku", "invoice_date",
                  "qty_billed", "unit_price", "invoice_total"]
PO_FIELDS = ["po_number", "customer", "sku", "qty_ordered", "agreed_unit_cost",
             "must_arrive_by"]
POD_FIELDS = ["pod_id", "invoice_id", "sku", "delivered_date", "qty_signed",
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
            d = Decimal(v.replace(",", ""))
            if d != d.to_integral_value():
                raise ValueError
            n = int(d)
        except (InvalidOperation, ValueError):
            self.fail(col, f"expected a whole number, got '{v}'")
        if n < 0:
            self.fail(col, f"must not be negative, got {n}")
        return n

    def amount(self, col: str, positive: bool = False, absolute: bool = False) -> Decimal:
        v = self.text(col, required=True)
        try:
            d = parse_amount(v)
            if absolute:
                d = abs(d)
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
            self.fail(col, f"expected a date (YYYY-MM-DD or MM/DD/YYYY), got '{v}'")


def _rows(path: Path, required: list[str], mapping: dict[str, str] | None = None) -> list[_Row]:
    """Read a CSV; headers are normalized, then renamed via `mapping` (source -> canonical)."""
    rename = {norm_header(k): norm_header(v) for k, v in (mapping or {}).items()}
    path = Path(path)
    if not path.is_file():
        raise InputError(f"missing input file: {path}")
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            canon = {h: rename.get(norm_header(h), norm_header(h))
                     for h in (reader.fieldnames or [])}
            header = list(canon.values())
            missing = [c for c in required if c not in header]
            if missing:
                raise InputError(f"{path.name}: missing required column(s): {', '.join(missing)}"
                                 f" (found: {', '.join(header) or 'no header'})")
            rows = []
            for line, raw in enumerate(reader, start=2):
                data = {canon[k]: (v or "").strip() for k, v in raw.items() if k is not None}
                if not any(data.values()):
                    continue  # skip blank lines
                rows.append(_Row(path, line, data))
            return rows
    except UnicodeDecodeError:
        raise InputError(f"{path.name}: not a UTF-8 text CSV file") from None
    except csv.Error as e:
        raise InputError(f"{path.name}: malformed CSV ({e})") from None


def _unique(items, key, rows, what: str) -> None:
    first: dict = {}
    for item, row in zip(items, rows):
        k = key(item)
        if k in first:
            label = " / SKU ".join(x for x in k if x) if isinstance(k, tuple) else k
            raise InputError(f"{row.path.name} row {row.line}: duplicate {what} '{label}'"
                             f" (first seen on row {first[k]})")
        first[k] = row.line


def _group(items, attr: str) -> dict[str, list]:
    out: dict[str, list] = {}
    for item in items:
        out.setdefault(getattr(item, attr), []).append(item)
    return out


def load_deductions(path: Path, mapping: dict | None = None) -> list[Deduction]:
    rows = _rows(path, ["deduction_id", "invoice_id", "deduction_code", "amount"], mapping)
    deds = [
        Deduction(
            deduction_id=r.text("deduction_id", required=True),
            customer=r.text("customer"),
            invoice_id=r.text("invoice_id", required=True),
            code=r.text("deduction_code", required=True).upper(),
            amount=r.amount("amount", positive=True, absolute=True),
            deduction_date=r.date("deduction_date"),
            memo=r.text("memo"),
            sku=r.text("sku"),
        )
        for r in rows
    ]
    _unique(deds, lambda d: d.deduction_id, rows, "deduction_id")
    return deds


def load_invoices(path: Path, mapping: dict | None = None) -> dict[str, list[Invoice]]:
    rows = _rows(path, ["invoice_id", "po_number", "qty_billed", "unit_price"], mapping)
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
    _unique(invs, lambda i: (i.invoice_id, i.sku), rows, "invoice line")
    return _group(invs, "invoice_id")


def load_pos(path: Path, mapping: dict | None = None) -> dict[str, list[PurchaseOrder]]:
    rows = _rows(path, ["po_number", "agreed_unit_cost", "must_arrive_by"], mapping)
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
    _unique(pos, lambda p: (p.po_number, p.sku), rows, "PO line")
    return _group(pos, "po_number")


def load_pods(path: Path, mapping: dict | None = None) -> dict[str, list[POD]]:
    rows = _rows(path, ["invoice_id", "delivered_date", "qty_signed"], mapping)
    pods = [
        POD(
            pod_id=r.text("pod_id"),
            invoice_id=r.text("invoice_id", required=True),
            delivered_date=r.date("delivered_date"),
            qty_signed=r.integer("qty_signed"),
            exceptions=r.text("exceptions"),
            signed_by=r.text("signed_by"),
            sku=r.text("sku"),
        )
        for r in rows
    ]
    _unique(pods, lambda p: (p.invoice_id, p.sku), rows, "POD line for invoice")
    return _group(pods, "invoice_id")


@dataclass
class Dataset:
    deductions: list[Deduction]
    invoices: dict[str, list[Invoice]]  # invoice_id -> lines (one per SKU)
    pos: dict[str, list[PurchaseOrder]]  # po_number -> lines
    pods: dict[str, list[POD]]  # invoice_id -> POD lines

    @classmethod
    def load(cls, data_dir: Path, columns: dict | None = None) -> "Dataset":
        """`columns`: optional {"deductions": {"Source Header": "canonical"}, ...}."""
        data_dir = Path(data_dir)
        if not data_dir.is_dir():
            raise InputError(f"data directory not found: {data_dir}")
        columns = columns or {}
        unknown = set(columns) - set(FILES)
        if unknown:
            raise InputError(f"column map: unknown file key(s) {sorted(unknown)}; "
                             f"expected some of {list(FILES)}")
        return cls(
            deductions=load_deductions(data_dir / FILES["deductions"], columns.get("deductions")),
            invoices=load_invoices(data_dir / FILES["invoices"], columns.get("invoices")),
            pos=load_pos(data_dir / FILES["purchase_orders"], columns.get("purchase_orders")),
            pods=load_pods(data_dir / FILES["pods"], columns.get("pods")),
        )


FILES = {"deductions": "deductions.csv", "invoices": "invoices.csv",
         "purchase_orders": "purchase_orders.csv", "pods": "pods.csv"}


def load_json_map(path: str | Path | None, what: str) -> dict:
    """Load a JSON object file (column map or code map) with friendly errors."""
    if not path:
        return {}
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise InputError(f"{what} file not found: {path}") from None
    except json.JSONDecodeError as e:
        raise InputError(f"{what} file {path.name} is not valid JSON: {e}") from None
    if not isinstance(data, dict):
        raise InputError(f"{what} file {path.name} must contain a JSON object")
    return data
