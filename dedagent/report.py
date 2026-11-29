"""Outputs: verdicts.csv, PDF dispute packets + .eml drafts (INVALID + PARTIAL), summary."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import date, timedelta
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
                  "retailer_code", "amount", "verdict", "disputable_amount", "rule", "reason",
                  "duplicate_of", "dispute_deadline", "days_to_deadline", "outcome",
                  "recovered_amount"]
REVIEW_FIELDS = ["deduction_id", "customer", "invoice_id", "sku", "retailer_code", "amount",
                 "deduction_date", "rule", "needs"]
DEFAULT_WINDOW = 30


def deadline(v: Verdict, window: int, as_of: date) -> tuple[date | None, int | None]:
    """Dispute deadline = deduction date + window days; days left as of `as_of`
    (negative = past). Only for verdicts that get a packet and have a deduction date."""
    dd = v.deduction.deduction_date
    if v.verdict not in DISPUTABLE or dd is None:
        return None, None
    due = dd + timedelta(days=window)
    return due, (due - as_of).days


def _window(window, v: Verdict) -> int:
    """`window` is a day count or a function of the verdict (per-retailer profiles)."""
    return window(v) if callable(window) else window


def write_verdicts(verdicts: list[Verdict], path: Path, window=DEFAULT_WINDOW,
                   as_of: date | None = None, ledger: dict | None = None) -> None:
    as_of = as_of or date.today()
    ledger = ledger or {}
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=VERDICT_FIELDS)
        w.writeheader()
        for v in verdicts:
            d = v.deduction
            due, left = deadline(v, _window(window, v), as_of)
            o = ledger.get(d.deduction_id)
            w.writerow(dict(deduction_id=d.deduction_id, customer=d.customer,
                            invoice_id=d.invoice_id, sku=d.sku, deduction_code=d.code,
                            retailer_code=d.retailer_code or d.code,
                            amount=f"{d.amount}", verdict=v.verdict,
                            disputable_amount=f"{v.disputable_amount}", rule=v.rule,
                            reason=v.reason, duplicate_of=v.duplicate_of or "",
                            dispute_deadline=due.isoformat() if due else "",
                            days_to_deadline="" if left is None else left,
                            outcome=o.outcome if o else "",
                            recovered_amount=f"{o.recovered}" if o else ""))


def write_review_queue(verdicts: list[Verdict], path: Path) -> int:
    """NEEDS_REVIEW rows with exactly what is missing (document or code rule)."""
    rows = [v for v in verdicts if v.verdict == NEEDS_REVIEW]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=REVIEW_FIELDS)
        w.writeheader()
        for v in sorted(rows, key=lambda v: -v.deduction.amount):
            d = v.deduction
            w.writerow(dict(deduction_id=d.deduction_id, customer=d.customer,
                            invoice_id=d.invoice_id, sku=d.sku,
                            retailer_code=d.retailer_code or d.code, amount=f"{d.amount}",
                            deduction_date=d.deduction_date.isoformat() if d.deduction_date
                            else "", rule=v.rule, needs="; ".join(v.missing) or v.reason))
    return len(rows)


def summary_json(s: dict) -> str:
    def conv(x):
        if isinstance(x, Decimal):
            return float(x)
        if isinstance(x, dict):
            return {k: conv(val) for k, val in x.items()}
        if isinstance(x, (list, tuple)):
            return [conv(i) for i in x]
        return x

    out = conv({k: v for k, v in s.items() if not k.startswith("by_") and k != "priority_text"})
    out["by_verdict"] = {k: dict(count=n, deducted=float(a), disputable=float(dp))
                         for k, (n, a, dp) in s["by_verdict"].items()}
    out["by_code"] = {k: dict(count=n, deducted=float(a), disputable=float(dp))
                      for k, (n, a, dp) in s["by_code"].items()}
    out["by_customer"] = {k: dict(count=n, deducted=float(a), disputable=float(dp))
                          for k, (n, a, dp) in s["by_customer"].items()}
    return json.dumps(out, indent=2) + "\n"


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
         *([f"Dispute packets      : {s['packets']} ({s['past_deadline']} open disputes past "
            f"their deadline as of {s['as_of']}; default window "
            f"{s['dispute_window_days']} days)",
            f"Retailer profiles    : {s['profiles']} loaded, {s['profile_matched']} of "
            f"{s['count']} deductions matched",
            f"Email drafts         : {s['emails']} in emails/ for open disputes "
            f"({s['emails_addressed']} with a recipient)",
            f"Review queue         : {s['review_queue']} deduction(s) in review_queue.csv"]
           if "packets" in s else []),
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


def write_packet(v: Verdict, path: Path, supplier: str, window: int = DEFAULT_WINDOW,
                 as_of: date | None = None) -> None:
    ss = getSampleStyleSheet()
    d = v.deduction
    as_of = as_of or date.today()
    due, left = deadline(v, window, as_of)
    if due is None:
        due_txt = "unknown (no deduction date)"
    elif left >= 0:
        due_txt = f"{due.isoformat()} ({left} day(s) remaining, {window}-day window)"
    else:
        due_txt = f"{due.isoformat()} (PASSED {-left} day(s) ago, {window}-day window)"
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.8 * inch,
                            rightMargin=0.8 * inch, topMargin=0.7 * inch,
                            title=f"Dispute {d.deduction_id}", author=supplier)
    story = [
        Paragraph(f"Deduction Dispute &mdash; {d.deduction_id}", ss["Title"]),
        Paragraph(f"From: <b>{esc(supplier)}</b> &nbsp;&nbsp; To: <b>{esc(d.customer)}</b> "
                  f"Accounts Payable / Deductions &nbsp;&nbsp; Date: {as_of.isoformat()}",
                  ss["Normal"]),
        Spacer(1, 10),
        Paragraph("Deduction", ss["Heading2"]),
        _table([["Deduction ID", d.deduction_id], ["Verdict", v.verdict], ["Customer", d.customer],
                ["Invoice", d.invoice_id + (f" (SKU {d.sku})" if d.sku else "")],
                ["Code", d.code + (f" (retailer code {d.retailer_code})"
                                   if d.retailer_code else "")],
                ["Deduction date", d.deduction_date.isoformat() if d.deduction_date else "-"],
                ["Retailer memo", d.memo or "-"], ["Amount deducted", f"${d.amount:,.2f}"],
                ["Amount disputed", f"${v.disputable_amount:,.2f}"],
                ["Dispute deadline", due_txt]],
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


def write_outputs(verdicts: list[Verdict], out_dir: Path, supplier: str,
                  window: int = DEFAULT_WINDOW, as_of: date | None = None,
                  sender: str = "", contacts: dict | None = None,
                  ledger: dict | None = None, profiles=None) -> dict:
    """Write every output. Packets cover all INVALID/PARTIAL deductions (evidence archive);
    email drafts only those with no recorded outcome yet, so nothing is sent twice."""
    from dedagent.emails import build_contacts, write_email
    from dedagent.outcomes import format_stats, stats, write_stats_csv
    from dedagent.profiles import Profiles
    contacts = build_contacts(contacts)
    ledger = ledger or {}
    profiles = profiles or Profiles()
    default_window = window

    def window_of(v: Verdict) -> int:
        return profiles.window(v.deduction.customer, default_window)
    as_of = as_of or date.today()
    out_dir = Path(out_dir)
    packets, emails = out_dir / "packets", out_dir / "emails"
    for folder, pattern in ((packets, "*.pdf"), (emails, "*.eml")):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(pattern):
            old.unlink()
    write_verdicts(verdicts, out_dir / "verdicts.csv", window_of, as_of, ledger)
    n = overdue = addressed = drafts = 0
    for v in verdicts:
        if v.verdict in DISPUTABLE:
            pdf = packets / f"dispute_{v.deduction.deduction_id}.pdf"
            write_packet(v, pdf, supplier, window_of(v), as_of)
            n += 1
            if v.deduction.deduction_id in ledger:
                continue  # already resolved: no deadline pressure, no new email
            due, left = deadline(v, window_of(v), as_of)
            overdue += left is not None and left < 0
            drafts += 1
            addressed += write_email(v, emails / f"dispute_{v.deduction.deduction_id}.eml", pdf,
                                     supplier, sender, contacts, due, left,
                                     to=profiles.contact(v.deduction.customer))
    s = summarize(verdicts)
    st = stats(verdicts, ledger)
    write_stats_csv(st, out_dir / "outcome_stats.csv")
    from dedagent.priority import format_priority, rank, summarize_priority, write_priority
    prio = rank(verdicts, ledger, window_of, as_of)
    write_priority(prio, out_dir / "priority.csv")
    matched = sum(1 for v in verdicts if profiles.get(v.deduction.customer))
    s.update(packets=n, emails=drafts, emails_addressed=addressed, outcomes=st,
             profiles=len(profiles), profile_matched=matched,
             review_queue=write_review_queue(verdicts, out_dir / "review_queue.csv"),
             dispute_window_days=window, as_of=as_of.isoformat(), past_deadline=overdue,
             priority=summarize_priority(prio), priority_text=format_priority(prio))
    (out_dir / "summary.txt").write_text(format_summary(s) + "\n" + s["priority_text"] + "\n"
                                         + format_stats(st), encoding="utf-8")
    (out_dir / "summary.json").write_text(summary_json(s), encoding="utf-8")
    return s

