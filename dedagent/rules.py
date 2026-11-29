"""Deterministic verdict rules. No AI: every verdict and dollar figure comes from here.

Evaluation order per deduction:
  1. DUPLICATE  - same invoice + code + amount already seen earlier -> INVALID
  2. UNKNOWN    - code not in {SHORT, PRICE, LATE}                    -> NEEDS_REVIEW
  3. MISSING    - invoice / PO / POD required by the code not found    -> NEEDS_REVIEW
  4. Code rule:
       SHORT: POD qty_signed >= invoice qty_billed and no exceptions -> INVALID
              POD short, no exceptions, deduction > shortage x unit price -> PARTIAL
              otherwise                                                 -> VALID
       PRICE: invoice unit_price <= PO agreed_unit_cost              -> INVALID, else VALID
       LATE:  POD delivered_date <= PO must_arrive_by                -> INVALID, else VALID

Disputable amount = full deduction when INVALID; the excess over the documented
shortage value when PARTIAL; else 0.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from dedagent.models import POD, Dataset, Deduction, Invoice, PurchaseOrder, money

INVALID = "INVALID"
VALID = "VALID"
NEEDS_REVIEW = "NEEDS_REVIEW"
PARTIAL = "PARTIAL"
DISPUTABLE = (INVALID, PARTIAL)  # verdicts that get a dispute packet

KNOWN_CODES = {"SHORT", "PRICE", "LATE"}
ZERO = Decimal("0.00")


@dataclass
class Verdict:
    deduction: Deduction
    verdict: str
    rule: str
    reason: str
    disputable_amount: Decimal = ZERO
    invoice: Invoice | None = None
    po: PurchaseOrder | None = None
    pod: POD | None = None
    duplicate_of: str | None = None
    evidence: list[tuple[str, str]] = field(default_factory=list)


def _missing(ded: Deduction, need: list[str], inv, po, pod) -> Verdict:
    return Verdict(ded, NEEDS_REVIEW, "MISSING_DOCS",
                   "Missing required document(s): " + ", ".join(need),
                   invoice=inv, po=po, pod=pod)


def evaluate_one(ded: Deduction, inv: Invoice | None, po: PurchaseOrder | None,
                 pod: POD | None) -> Verdict:
    """Apply code rules (steps 2-4) to a single, non-duplicate deduction."""
    if ded.code not in KNOWN_CODES:
        return Verdict(ded, NEEDS_REVIEW, "UNKNOWN_CODE",
                       f"Deduction code '{ded.code}' has no rule; route to a human.",
                       invoice=inv, po=po, pod=pod)

    required = {"SHORT": ["invoice", "pod"], "PRICE": ["invoice", "po"],
                "LATE": ["invoice", "po", "pod"]}[ded.code]
    present = {"invoice": inv, "po": po, "pod": pod}
    need = [d for d in required if present[d] is None]
    if need:
        return _missing(ded, need, inv, po, pod)

    if ded.code == "SHORT":
        ev = [("Invoice qty billed", str(inv.qty_billed)),
              ("POD qty signed", str(pod.qty_signed)),
              ("POD exceptions", pod.exceptions or "None"),
              ("POD signed by", pod.signed_by or "-")]
        if pod.qty_signed >= inv.qty_billed and not pod.exceptions:
            return Verdict(ded, INVALID, "SHORT_POD_CLEAN",
                           f"POD signed for {pod.qty_signed} units against {inv.qty_billed} "
                           f"billed with no exceptions noted; shipment received in full.",
                           ded.amount, inv, po, pod, evidence=ev)
        if not pod.exceptions:
            short_qty = inv.qty_billed - pod.qty_signed
            supported = money(short_qty * inv.unit_price)
            ev.append(("Documented shortage value",
                       f"{short_qty} x ${inv.unit_price} = ${supported}"))
            if ded.amount > supported:
                excess = ded.amount - supported
                return Verdict(ded, PARTIAL, "SHORT_OVERCLAIM",
                               f"POD confirms {short_qty} unit(s) short, worth ${supported} at "
                               f"${inv.unit_price}/unit; deduction of ${ded.amount} exceeds it "
                               f"by ${excess}.", excess, inv, po, pod, evidence=ev)
        why = (f"POD notes exception: '{pod.exceptions}'" if pod.exceptions
               else f"POD signed {pod.qty_signed} < {inv.qty_billed} billed")
        return Verdict(ded, VALID, "SHORT_SUPPORTED", why + "; shortage supported.",
                       invoice=inv, po=po, pod=pod, evidence=ev)

    if ded.code == "PRICE":
        ev = [("Invoice unit price", f"${inv.unit_price}"),
              ("PO agreed unit cost", f"${po.agreed_unit_cost}"),
              ("PO number", po.po_number)]
        if inv.unit_price <= po.agreed_unit_cost:
            return Verdict(ded, INVALID, "PRICE_AT_OR_BELOW_PO",
                           f"Invoiced at ${inv.unit_price}/unit, at or below PO agreed cost "
                           f"${po.agreed_unit_cost}/unit.",
                           ded.amount, inv, po, pod, evidence=ev)
        return Verdict(ded, VALID, "PRICE_ABOVE_PO",
                       f"Invoiced ${inv.unit_price}/unit exceeds PO cost ${po.agreed_unit_cost}.",
                       invoice=inv, po=po, pod=pod, evidence=ev)

    # LATE
    ev = [("PO must-arrive-by", po.must_arrive_by.isoformat() if po.must_arrive_by else "-"),
          ("POD delivered", pod.delivered_date.isoformat() if pod.delivered_date else "-"),
          ("POD signed by", pod.signed_by or "-")]
    if po.must_arrive_by is None or pod.delivered_date is None:
        return _missing(ded, ["must-arrive-by date" if po.must_arrive_by is None
                              else "POD delivery date"], inv, po, pod)
    if pod.delivered_date <= po.must_arrive_by:
        return Verdict(ded, INVALID, "LATE_ON_TIME",
                       f"Delivered {pod.delivered_date} on or before must-arrive-by "
                       f"{po.must_arrive_by}.", ded.amount, inv, po, pod, evidence=ev)
    days = (pod.delivered_date - po.must_arrive_by).days
    return Verdict(ded, VALID, "LATE_CONFIRMED",
                   f"Delivered {pod.delivered_date}, {days} day(s) after must-arrive-by "
                   f"{po.must_arrive_by}.", invoice=inv, po=po, pod=pod, evidence=ev)


def evaluate(ds: Dataset) -> list[Verdict]:
    seen: dict[tuple[str, str, Decimal], str] = {}
    out: list[Verdict] = []
    for ded in ds.deductions:
        inv = ds.invoices.get(ded.invoice_id)
        po = ds.pos.get(inv.po_number) if inv else None
        pod = ds.pods.get(ded.invoice_id)
        key = (ded.invoice_id, ded.code, ded.amount)
        if key in seen:
            first = seen[key]
            out.append(Verdict(
                ded, INVALID, "DUPLICATE",
                f"Duplicate of deduction {first}: same invoice {ded.invoice_id}, "
                f"code {ded.code}, amount ${ded.amount}.",
                ded.amount, inv, po, pod, duplicate_of=first,
                evidence=[("Original deduction", first), ("Invoice", ded.invoice_id),
                          ("Code", ded.code), ("Amount", f"${ded.amount}")]))
            continue
        seen[key] = ded.deduction_id
        out.append(evaluate_one(ded, inv, po, pod))
    return out
