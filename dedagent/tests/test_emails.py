import email
import json
from datetime import date
from decimal import Decimal
from email import policy

import pytest

from dedagent.cli import main
from dedagent.emails import build_contacts, write_email
from dedagent.models import Deduction, InputError
from dedagent.rules import INVALID, PARTIAL, Verdict


def read(path):
    return email.message_from_bytes(path.read_bytes(), policy=policy.default)


def make(tmp_path, verdict, disputable, **kw):
    d = Deduction("D1", "Acme Mart", "INV-1", "SHORT", Decimal("100.00"), date(2026, 9, 1),
                  retailer_code=kw.get("rc", ""))
    v = Verdict(d, verdict, "R", "the reason", Decimal(disputable),
                evidence=[("POD qty signed", "100")])
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    out = tmp_path / "d.eml"
    found = write_email(v, out, pdf, "Supplier Co", kw.get("sender", ""),
                        build_contacts(kw.get("contacts")), date(2026, 10, 1), kw.get("left", 5))
    return read(out), found


def test_invalid_draft(tmp_path):
    m, found = make(tmp_path, INVALID, "100.00", sender="Dana <ar@sup.example>",
                    contacts={" acme  MART ": "ded@acme.example"}, rc="S01")
    assert found and m["To"] == "ded@acme.example" and m["From"] == "Dana <ar@sup.example>"
    assert m["Subject"] == "Dispute: deduction D1 / invoice INV-1 - $100.00"
    assert m["X-Unsent"] == "1"
    text = m.get_body(("plain",)).get_content()
    assert "reverse this deduction in full and remit $100.00" in text
    assert "SHORT (your code S01)" in text and "POD qty signed: 100" in text
    assert "deadline 2026-10-01" in text and text.rstrip().endswith("Supplier Co")
    [att] = list(m.iter_attachments())
    assert att.get_filename() == "p.pdf" and att.get_content() == b"%PDF-1.4 test"


def test_partial_draft_and_past_deadline(tmp_path):
    m, found = make(tmp_path, PARTIAL, "30.00", left=-3)
    assert not found and m["To"] is None
    assert m["Subject"].startswith("Partial dispute:")
    text = m.get_body(("plain",)).get_content()
    assert "accept $70.00" in text and "remaining $30.00" in text
    assert "within the dispute window" not in text  # deadline already passed
    assert text.rstrip().endswith("Regards,\nSupplier Co")  # no sender: supplier signs once


def test_bad_contact_rejected():
    with pytest.raises(InputError, match="no valid email"):
        build_contacts({"Acme": "not-an-email"})


def test_cli_writes_one_draft_per_packet(tmp_path):
    contacts = tmp_path / "contacts.json"
    from dedagent.synth import RETAILERS
    book = {name: f"ap@{name.split()[0].lower()}.example" for name in RETAILERS}
    contacts.write_text(json.dumps(book))
    out = tmp_path / "out"
    assert main(["demo", "--data", str(tmp_path / "data"), "--out", str(out),
                 "--sender", "AR <ar@sup.example>", "--contacts", str(contacts)]) == 0
    from dedagent.outcomes import load_ledger
    resolved = {f"dispute_{i}" for i in load_ledger(tmp_path / "data")}
    pdfs = {p.stem for p in (out / "packets").glob("*.pdf")}
    emls = {p.stem for p in (out / "emails").glob("*.eml")}
    assert resolved and resolved < pdfs  # demo ships a simulated ledger
    assert emls == pdfs - resolved  # drafts only for disputes still open
    s = json.loads((out / "summary.json").read_text())
    addressed = [p for p in (out / "emails").glob("*.eml") if read(p)["To"]]
    assert s["emails"] == s["emails_addressed"] == len(emls) == len(addressed) > 0
    from dedagent.synth import PROFILES
    profile_to = {p["name"]: p["contact"] for p in PROFILES if "contact" in p}
    for p in addressed:
        m = read(p)
        customer = m.get_body(("plain",)).get_content().split(" team,")[0][6:]
        # a retailer profile's contact wins over --contacts; others fall back to it
        assert m["To"] == profile_to.get(customer, book[customer])
