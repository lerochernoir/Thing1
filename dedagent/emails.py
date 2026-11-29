"""Ready-to-send dispute email drafts (.eml) with the PDF packet attached.

An .eml file opens as a draft in Outlook (X-Unsent header), Apple Mail and
Thunderbird. Recipient comes from an optional contacts map
{"Retailer Name": "deductions@retailer.example"}; otherwise To is left blank.
Text is fixed templates filled from rule output. No AI.
"""
from __future__ import annotations

from datetime import date
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from pathlib import Path

from dedagent.models import InputError
from dedagent.rules import INVALID, Verdict


def build_contacts(raw: dict | None) -> dict[str, str]:
    """Normalize {customer: email}; keys match case/space-insensitively."""
    out = {}
    for name, addr in (raw or {}).items():
        addr = str(addr).strip()
        if "@" not in parseaddr(addr)[1]:
            raise InputError(f"contacts map: '{name}' has no valid email address ('{addr}')")
        out[" ".join(str(name).lower().split())] = addr
    return out


def subject(v: Verdict) -> str:
    d = v.deduction
    kind = "Dispute" if v.verdict == INVALID else "Partial dispute"
    return (f"{kind}: deduction {d.deduction_id} / invoice {d.invoice_id} "
            f"- ${v.disputable_amount:,.2f}")


def body(v: Verdict, supplier: str, sender: str, due: date | None, days_left: int | None) -> str:
    d = v.deduction
    code = d.code + (f" (your code {d.retailer_code})" if d.retailer_code else "")
    taken = f" on {d.deduction_date.isoformat()}" if d.deduction_date else ""
    lines = [
        f"Hello {d.customer or 'Deductions'} team,",
        "",
        f"{supplier} is disputing deduction {d.deduction_id}, taken{taken} against invoice "
        f"{d.invoice_id}" + (f" (SKU {d.sku})" if d.sku else "") + f": {code}, "
        f"${d.amount:,.2f}.",
        "",
        "Finding:",
        f"  {v.reason}",
        "",
        "Evidence:",
        *[f"  - {label}: {value}" for label, value in v.evidence],
        "",
    ]
    if v.verdict == INVALID:
        lines.append(f"We ask that you reverse this deduction in full and remit "
                     f"${v.disputable_amount:,.2f}.")
    else:
        supported = d.amount - v.disputable_amount
        lines.append(f"We accept ${supported:,.2f} of this deduction as documented and ask "
                     f"that you reverse the remaining ${v.disputable_amount:,.2f}.")
    if due is not None and days_left is not None and days_left >= 0:
        lines.append(f"This dispute is submitted within the dispute window "
                     f"(deadline {due.isoformat()}).")
    lines += [
        "",
        f"The attached dispute packet (dispute_{d.deduction_id}.pdf) lists the supporting "
        f"documents. If you hold documentation that supports the deduction, please send it "
        f"within 30 days.",
        "",
        "Regards,",
        *([parseaddr(sender)[0] or sender] if sender else []),
        supplier,
        "",
    ]
    return "\n".join(lines)


def write_email(v: Verdict, path: Path, pdf: Path, supplier: str, sender: str,
                contacts: dict[str, str], due: date | None, days_left: int | None,
                to: str = "") -> bool:
    """Write one .eml draft. `to` (e.g. from a retailer profile) wins over `contacts`.
    Returns True if a recipient was found."""
    msg = EmailMessage()
    to = to or contacts.get(" ".join(v.deduction.customer.lower().split()), "")
    if to:
        msg["To"] = to
    if sender:
        name, addr = parseaddr(sender)
        msg["From"] = formataddr((name, addr)) if addr else sender
    msg["Subject"] = subject(v)
    msg["X-Unsent"] = "1"  # Outlook opens it as an editable draft
    msg.set_content(body(v, supplier, sender, due, days_left))
    msg.add_attachment(Path(pdf).read_bytes(), maintype="application", subtype="pdf",
                       filename=Path(pdf).name)
    Path(path).write_bytes(bytes(msg))
    return bool(to)
