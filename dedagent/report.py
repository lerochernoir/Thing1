"""Outputs: verdicts.csv, PDF dispute packets (INVALID + PARTIAL), summary."""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape as esc

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from dedagent.rules import DISPUTABLE, INVALID, NEEDS_REVIEW, PARTIAL, VALID, ZERO, Verdict

VERDICT_FIELDS = ["deduction_id", "customer", "invoice_id", "sku", "deduction_code",
                  "retailer_code", "amount",
                  "verdict", "disputable_amount", "rule", "reason", "duplicate_of"]


def write_verdicts(verdicts: list[Verdict], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=VERDICT_FIELDS)
        w.writeheader()
        for v in verdicts:
            d = v.deduction
            w.writerow(dict(deduction_id=d.deduction_id, customer=d.customer,
                            invoice_id=d.invoice_id, sku=d.sku, deduction_code=d.code,
                            retailer_code=d.retailer_code or d.code,
                            amount=f"{d.amount}", verdict=v.verdict,
                            disputable_amount=f"{v.disputable_amount}", rule=v.rule,
                            reason=v.reason, duplicate_of=v.duplicate_of or ""))


def summarize(verdicts: list[Verdict]) -> dict:
    tot = lambda vs, attr="amount": sum(  # noqa: E731
        ((v.deduction.amount if attr == "amount" else v.disputable_amount) for v in vs), ZERO)
    by_verdict = defaultdict(list)
    by_code = defaultdict(list)
    by_customer = defaultdict(list)
    for v in verdicts:
        by_verdict[v.verdict].append(v)
        by_code["DUPLICATE" if v.rule == "DUPLICATE" else v.deduction.code].append(v)
        by_customer[v.deduction.customer].append(v)
    deducted, disputable = tot(verdicts), tot(verdicts, "disp")
    return {
        "count": len(verdicts),
        "total_deducted": deducted,
        "total_disputable": disputable,
        "recovery_rate": (disputable / deducted * 100).quantize(Decimal("0.1")) if deducted else ZERO,
        "by_verdict": {k: (len(by_verdict[k]), tot(by_verdict[k]), tot(by_verdict[k], "disp"))
                       for k in (INVALID, PARTIAL, VALID, NEEDS_REVIEW)},
        "by_code": {k: (len(vs), tot(vs), tot(vs, "disp")) for k, vs in sorted(by_code.items())},
        "by_customer": {k: (len(vs), tot(vs), tot(vs, "disp"))
                        for k, vs in sorted(by_customer.items(),
                                            key=lambda kv: -tot(kv[1], "disp"))},
    }


def format_summary(s: dict) -> str:
    L = ["DEDUCTION SUMMARY", "=" * 62,
         f"Deductions evaluated : {s['count']}",
         f"$ deducted           : ${s['total_deducted']:>12,.2f}",
         f"$ disputable         : ${s['total_disputable']:>12,.2f}  ({s['recovery_rate']}%)",
         "", f"{'By verdict':<16}{'count':>6}{'deducted':>17}{'disputable':>17}", "-" * 62]
    for k, (n, amt, disp) in s["by_verdict"].items():
        L.append(f"  {k:<14}{n:>6}   ${amt:>12,.2f}   ${disp:>12,.2f}")
    L += ["", f"{'By code':<16}{'count':>6}{'deducted':>17}{'disputable':>17}", "-" * 62]
    for k, (n, amt, disp) in s["by_code"].items():
        L.append(f"  {k:<14}{n:>6}   ${amt:>12,.2f}   ${disp:>12,.2f}")
    L += ["", f"{'By customer':<26}{'count':>6}{'deducted':>15}{'disputable':>15}", "-" * 62]
    for k, (n, amt, disp) in s["by_customer"].items():
        L.append(f"  {k:<24}{n:>6} ${amt:>12,.2f} ${disp:>12,.2f}")
    return "\n".join(L) + "\n"


def _table(rows, widths):
    t = Table(rows, colWidths=widths)
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
        ("FONT", (0, 0), (0, -1), "Helvetica-Bold", 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EEF2F7")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


def write_packet(v: Verdict, path: Path, supplier: str) -> None:
    ss = getSampleStyleSheet()
    d = v.deduction
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.8 * inch,
                            rightMargin=0.8 * inch, topMargin=0.7 * inch,
                            title=f"Dispute {d.deduction_id}", author=supplier)
    story = [
        Paragraph(f"Deduction Dispute &mdash; {d.deduction_id}", ss["Title"]),
        Paragraph(f"From: <b>{esc(supplier)}</b> &nbsp;&nbsp; To: <b>{esc(d.customer)}</b> "
                  f"Accounts Payable / Deductions &nbsp;&nbsp; Date: {date.today().isoformat()}",
                  ss["Normal"]),
        Spacer(1, 10),
        Paragraph("Deduction", ss["Heading2"]),
        _table([["Deduction ID", d.deduction_id], ["Verdict", v.verdict], ["Customer", d.customer],
                ["Invoice", d.invoice_id + (f" (SKU {d.sku})" if d.sku else "")],
                ["Code", d.code + (f" (retailer code {d.retailer_code})"
                                   if d.retailer_code else "")],
                ["Deduction date", d.deduction_date.isoformat() if d.deduction_date else "-"],
                ["Retailer memo", d.memo or "-"], ["Amount deducted", f"${d.amount:,.2f}"]],
               [1.8 * inch, 4.9 * inch]),
        Paragraph("Finding", ss["Heading2"]),
        Paragraph(f"<b>Rule {v.rule}:</b> {esc(v.reason)}", ss["Normal"]),
        Spacer(1, 6),
        _table(v.evidence or [["-", "-"]], [1.8 * inch, 4.9 * inch]),
    ]
    docs, seen_po = [], set()
    for ln in v.lines:
        inv, po, pod = ln.invoice, ln.po, ln.pod
        if inv:
            docs.append(["Invoice", f"{inv.invoice_id} dated {inv.invoice_date} | SKU {inv.sku} | "
                                    f"{inv.qty_billed} @ ${inv.unit_price} = ${inv.total:,.2f}"])
        if po and (po.po_number, po.sku) not in seen_po:
            seen_po.add((po.po_number, po.sku))
            docs.append(["Purchase order", f"{po.po_number}"
                                           + (f" | SKU {po.sku}" if po.sku else "")
                                           + f" | {po.qty_ordered} ordered @ "
                                           f"${po.agreed_unit_cost} | MABD {po.must_arrive_by}"])
        if pod:
            docs.append(["Proof of delivery", f"{pod.pod_id or '-'}"
                                              + (f" | SKU {pod.sku}" if pod.sku else "")
                                              + f" | delivered {pod.delivered_date} | "
                                              f"{pod.qty_signed} signed by {pod.signed_by or '-'}"
                                              f" | exceptions: {pod.exceptions or 'none'}"])
    if docs:
        story += [Paragraph("Supporting documents (attached)", ss["Heading2"]),
                  _table([[a, Paragraph(esc(b), ss["BodyText"])] for a, b in docs],
                         [1.8 * inch, 4.9 * inch])]
    story += [
        Paragraph("Request", ss["Heading2"]),
        Paragraph(f"Based on the documents above, deduction {d.deduction_id} is "
                  + ("not supported. Please reverse the deduction"
                     if v.verdict == INVALID else
                     f"supported only up to ${d.amount - v.disputable_amount:,.2f}. "
                     f"Please reverse the unsupported portion")
                  + f" and remit <b>${v.disputable_amount:,.2f}</b> "
                  f"against invoice {d.invoice_id}, or provide documentation supporting the "
                  f"claim within 30 days.", ss["Normal"]),
    ]
    doc.build(story)


def write_outputs(verdicts: list[Verdict], out_dir: Path, supplier: str) -> dict:
    out_dir = Path(out_dir)
    packets = out_dir / "packets"
    packets.mkdir(parents=True, exist_ok=True)
    for old in packets.glob("*.pdf"):
        old.unlink()
    write_verdicts(verdicts, out_dir / "verdicts.csv")
    n = 0
    for v in verdicts:
        if v.verdict in DISPUTABLE:
            write_packet(v, packets / f"dispute_{v.deduction.deduction_id}.pdf", supplier)
            n += 1
    s = summarize(verdicts)
    s["packets"] = n
    (out_dir / "summary.txt").write_text(format_summary(s), encoding="utf-8")
    return s

