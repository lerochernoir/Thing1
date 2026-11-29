"""Deterministic verdict rules. No AI: every verdict and dollar figure comes from here.

Evaluation order per deduction:
  1. DUPLICATE  - same invoice + sku + code + amount already seen earlier -> INVALID
  2. UNKNOWN    - code not in {SHORT, PRICE, LATE}                          -> NEEDS_REVIEW
  3. MISSING    - invoice / PO / POD line required by the code not found     -> NEEDS_REVIEW
  4. Code rule, evaluated per invoice line in scope (the deduction's SKU, or every
     line of the invoice when the deduction names no SKU):
       SHORT: every line: POD qty_signed >= qty_billed, no exceptions  -> INVALID
              no exceptions, deduction > sum(short qty x unit price)   -> PARTIAL
              otherwise                                                -> VALID
       PRICE: every line: invoice unit_price <= PO agreed_unit_cost    -> INVALID
              deduction > sum((price - PO cost) x qty billed)          -> PARTIAL
              otherwise                                                -> VALID
       LATE:  every line: POD delivered_date <= PO must_arrive_by      -> INVALID, else VALID

Disputable amount = full deduction when INVALID; the excess over the documented
shortage or overcharge value when PARTIAL; else 0.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal

from dedagent.models import (POD, Dataset, Deduction, InputError, Invoice, PurchaseOrder,
                             money)

INVALID = "INVALID"
VALID = "VALID"
NEEDS_REVIEW = "NEEDS_REVIEW"
PARTIAL = "PARTIAL"
DISPUTABLE = (INVALID, PARTIAL)  # verdicts that get a dispute packet

KNOWN_CODES = {"SHORT", "PRICE", "LATE"}
REQUIRED_DOCS = {"SHORT": ("invoice", "pod"), "PRICE": ("invoice", "po"),
                 "LATE": ("invoice", "po", "pod")}
ZERO = Decimal("0.00")


@dataclass
class Line:
    """One invoice line with its matched PO line and POD line (any may be missing)."""
    sku: str
    invoice: Invoice | None = None
    po: PurchaseOrder | None = None
    pod: POD | None = None


@dataclass
class Verdict:
    deduction: Deduction
    verdict: str
    rule: str
    reason: str
    disputable_amount: Decimal = ZERO
    lines: list[Line] = field(default_factory=list)
    duplicate_of: str | None = None
    evidence: list[tuple[str, str]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def match(rows: list, sku: str):
    """Pick the row for `sku`. A lone row with no SKU (or a lookup with no SKU against
    a lone row) matches too, so single-SKU files without a sku column keep working."""
    hit = [r for r in rows if r.sku == sku]
    if len(hit) == 1:
        return hit[0]
    if len(rows) == 1 and (not rows[0].sku or not sku):
        return rows[0]
    return None


def resolve_lines(ded: Deduction, ds: Dataset) -> list[Line]:
    """Invoice lines in scope for a deduction, each joined to its PO and POD line."""
    inv_rows = ds.invoices.get(ded.invoice_id, [])
    if ded.sku:
        inv = match(inv_rows, ded.sku)
        scope = [(ded.sku, inv)]
    else:
        scope = [(r.sku, r) for r in inv_rows] or [("", None)]
    lines = []
    for sku, inv in scope:
        po = match(ds.pos.get(inv.po_number, []), inv.sku) if inv else None
        pod = match(ds.pods.get(ded.invoice_id, []), inv.sku if inv else sku)
        lines.append(Line(sku, inv, po, pod))
    return lines


def _label(line: Line, multi: bool, text: str) -> str:
    return f"[{line.sku}] {text}" if multi and line.sku else text


def evaluate_one(ded: Deduction, lines: list[Line]) -> Verdict:
    """Apply code rules (steps 2-4) to a single, non-duplicate deduction."""
    if ded.code not in KNOWN_CODES:
        return Verdict(ded, NEEDS_REVIEW, "UNKNOWN_CODE",
                       f"Deduction code '{ded.code}' has no rule; route to a human.",
                       lines=lines, missing=[f"rule for code {ded.code}"])

    multi = len(lines) > 1
    need = []
    for ln in lines:
        for doc in REQUIRED_DOCS[ded.code]:
            if doc == "po" and ln.invoice is None:
                continue  # the PO is found through the invoice; report the invoice only
            if getattr(ln, doc) is None:
                if doc == "invoice":
                    what = f"invoice {ded.invoice_id}"
                elif doc == "po":
                    what = f"PO {ln.invoice.po_number}"
                else:
                    what = f"POD for invoice {ded.invoice_id}"
                need.append(what + (f" (SKU {ln.sku})" if ln.sku else ""))
    if ded.code == "LATE" and not need:
        for ln in lines:
            if ln.po.must_arrive_by is None:
                need.append(f"must-arrive-by date on PO {ln.po.po_number}")
            if ln.pod.delivered_date is None:
                need.append(f"delivery date on POD {ln.pod.pod_id or ded.invoice_id}")
    if need:
        return Verdict(ded, NEEDS_REVIEW, "MISSING_DOCS",
                       "Missing required document(s): " + ", ".join(need),
                       lines=lines, missing=need)

    ev: list[tuple[str, str]] = []

    if ded.code == "SHORT":
        clean, exceptions, supported, shorts = True, [], ZERO, []
        for ln in lines:
            inv, pod = ln.invoice, ln.pod
            ev += [(_label(ln, multi, "Invoice qty billed"), str(inv.qty_billed)),
                   (_label(ln, multi, "POD qty signed"), str(pod.qty_signed)),
                   (_label(ln, multi, "POD exceptions"), pod.exceptions or "None")]
            if pod.exceptions:
                clean = False
                exceptions.append(pod.exceptions)
            elif pod.qty_signed < inv.qty_billed:
                clean = False
                q = inv.qty_billed - pod.qty_signed
                value = money(q * inv.unit_price)
                supported += value
                shorts.append(f"{q} x ${inv.unit_price}")
                ev.append((_label(ln, multi, "Documented shortage value"),
                           f"{q} x ${inv.unit_price} = ${value}"))
        ev.append(("POD signed by", ", ".join(sorted({ln.pod.signed_by or "-" for ln in lines}))))
        if clean:
            billed = sum(ln.invoice.qty_billed for ln in lines)
            signed = sum(ln.pod.qty_signed for ln in lines)
            return Verdict(ded, INVALID, "SHORT_POD_CLEAN",
                           f"POD signed for {signed} units against {billed} billed with no "
                           f"exceptions noted; shipment received in full.",
                           ded.amount, lines, evidence=ev)
        if exceptions:
            return Verdict(ded, VALID, "SHORT_SUPPORTED",
                           f"POD notes exception: '{'; '.join(exceptions)}'; shortage supported.",
                           lines=lines, evidence=ev)
        if ded.amount > supported:
            excess = ded.amount - supported
            return Verdict(ded, PARTIAL, "SHORT_OVERCLAIM",
                           f"POD confirms shortage of {' + '.join(shorts)} = ${supported}; "
                           f"deduction of ${ded.amount} exceeds it by ${excess}.",
                           excess, lines, evidence=ev)
        return Verdict(ded, VALID, "SHORT_SUPPORTED",
                       f"POD confirms shortage of {' + '.join(shorts)} = ${supported}; "
                       f"deduction of ${ded.amount} is within it.", lines=lines, evidence=ev)

    if ded.code == "PRICE":
        over = []
        for ln in lines:
            inv, po = ln.invoice, ln.po
            ev += [(_label(ln, multi, "Invoice unit price"), f"${inv.unit_price}"),
                   (_label(ln, multi, "PO agreed unit cost"), f"${po.agreed_unit_cost}")]
            if inv.unit_price > po.agreed_unit_cost:
                over.append(_label(ln, multi, f"${inv.unit_price} > PO ${po.agreed_unit_cost}"))
        ev.append(("PO number", ", ".join(sorted({ln.po.po_number for ln in lines}))))
        if not over:
            if multi:
                why = "Every line invoiced at or below its PO agreed cost."
            else:
                inv, po = lines[0].invoice, lines[0].po
                why = (f"Invoiced at ${inv.unit_price}/unit, at or below PO agreed cost "
                       f"${po.agreed_unit_cost}/unit.")
            return Verdict(ded, INVALID, "PRICE_AT_OR_BELOW_PO", why, ded.amount, lines,
                           evidence=ev)
        supported = sum((money((ln.invoice.unit_price - ln.po.agreed_unit_cost)
                               * ln.invoice.qty_billed)
                         for ln in lines if ln.invoice.unit_price > ln.po.agreed_unit_cost), ZERO)
        ev.append(("Documented overcharge",
                   " + ".join(f"({ln.invoice.unit_price} - {ln.po.agreed_unit_cost}) x "
                              f"{ln.invoice.qty_billed}" for ln in lines
                              if ln.invoice.unit_price > ln.po.agreed_unit_cost)
                   + f" = ${supported}"))
        if ded.amount > supported:
            excess = ded.amount - supported
            return Verdict(ded, PARTIAL, "PRICE_OVERCLAIM",
                           "Invoiced above PO cost: " + "; ".join(over) + f". Documented "
                           f"overcharge is ${supported}; deduction of ${ded.amount} exceeds it "
                           f"by ${excess}.", excess, lines, evidence=ev)
        return Verdict(ded, VALID, "PRICE_ABOVE_PO",
                       "Invoiced above PO cost: " + "; ".join(over) + f". Deduction of "
                       f"${ded.amount} is within the documented overcharge of ${supported}.",
                       lines=lines, evidence=ev)

    # LATE
    late = []
    for ln in lines:
        po, pod = ln.po, ln.pod
        ev += [(_label(ln, multi, "PO must-arrive-by"), po.must_arrive_by.isoformat()),
               (_label(ln, multi, "POD delivered"), pod.delivered_date.isoformat())]
        if pod.delivered_date > po.must_arrive_by:
            days = (pod.delivered_date - po.must_arrive_by).days
            late.append(_label(ln, multi, f"delivered {pod.delivered_date}, {days} day(s) "
                                          f"after must-arrive-by {po.must_arrive_by}"))
    if not late:
        if multi:
            why = "Every line delivered on or before its must-arrive-by date."
        else:
            why = (f"Delivered {lines[0].pod.delivered_date} on or before must-arrive-by "
                   f"{lines[0].po.must_arrive_by}.")
        return Verdict(ded, INVALID, "LATE_ON_TIME", why, ded.amount, lines, evidence=ev)
    why = "; ".join(late)
    return Verdict(ded, VALID, "LATE_CONFIRMED", why[0].upper() + why[1:] + ".",
                   lines=lines, evidence=ev)


def build_code_map(raw: dict | None) -> dict[str, str]:
    """Validate a retailer-code map like {"S01": "SHORT", "shrt": "SHORT"}."""
    out = {}
    for src, dst in (raw or {}).items():
        target = str(dst).strip().upper()
        if target not in KNOWN_CODES:
            raise InputError(f"code map: '{src}' maps to '{dst}'; target must be one of "
                             f"{', '.join(sorted(KNOWN_CODES))}")
        out[str(src).strip().upper()] = target
    return out


def apply_code_map(ded: Deduction, code_map: dict[str, str]) -> Deduction:
    target = code_map.get(ded.code)
    if target is None or target == ded.code:
        return ded
    return replace(ded, code=target, retailer_code=ded.code)


def evaluate(ds: Dataset, code_map: dict | None = None, profiles=None) -> list[Verdict]:
    """Judge every deduction. `code_map` remaps retailer codes globally; a retailer profile's
    codes take precedence for that retailer. Unmapped unknowns stay NEEDS_REVIEW."""
    cmap = build_code_map(code_map)

    def mapped(d: Deduction) -> Deduction:
        own = profiles.codes(d.customer) if profiles else {}
        return apply_code_map(d, {**cmap, **build_code_map(own)} if own else cmap)

    seen: dict[tuple, str] = {}
    out: list[Verdict] = []
    for ded in (mapped(d) for d in ds.deductions):
        lines = resolve_lines(ded, ds)
        key = (ded.invoice_id, ded.sku, ded.code, ded.amount)
        if key in seen:
            first = seen[key]
            out.append(Verdict(
                ded, INVALID, "DUPLICATE",
                f"Duplicate of deduction {first}: same invoice {ded.invoice_id}"
                + (f", SKU {ded.sku}" if ded.sku else "")
                + f", code {ded.code}, amount ${ded.amount}.",
                ded.amount, lines, duplicate_of=first,
                evidence=[("Original deduction", first), ("Invoice", ded.invoice_id),
                          ("Code", ded.code), ("Amount", f"${ded.amount}")]))
            continue
        seen[key] = ded.deduction_id
        out.append(evaluate_one(ded, lines))
    return out
