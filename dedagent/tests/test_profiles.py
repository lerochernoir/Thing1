import csv
import email
import json
from email import policy

import pytest

from dedagent.cli import main
from dedagent.models import Dataset, InputError
from dedagent.profiles import load_profiles
from dedagent.rules import evaluate


def write(d, name, text):
    (d / name).write_text(text.strip() + "\n")


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    write(d, "invoices.csv", "invoice_id,po_number,customer,qty_billed,unit_price\n"
                             "I1,P1,Acme Mart,10,1.00\nI2,P2,Other Co,10,1.00")
    write(d, "purchase_orders.csv", "po_number,agreed_unit_cost,must_arrive_by\n"
                                    "P1,1.00,2026-06-10\nP2,1.00,2026-06-10")
    write(d, "pods.csv", "invoice_id,delivered_date,qty_signed\nI1,2026-06-09,10\n"
                         "I2,2026-06-09,10")
    write(d, "deductions.csv", "deduction_id,customer,invoice_id,deduction_code,amount,"
                               "deduction_date\n"
                               "D1,ACME  mart,I1,X9,5,2026-09-01\n"   # alias-free name match
                               "D2,AM,I1,LT,6,2026-09-01\n"           # alias match
                               "D3,Other Co,I2,X9,7,2026-09-01\n")    # no profile
    (d / "profiles").mkdir()
    (d / "profiles" / "acme.json").write_text(json.dumps({
        "name": "Acme Mart", "aliases": ["AM"], "dispute_window_days": 10,
        "contact": "Claims <claims@acme.example>", "codes": {"x9": "short", "LT": "LATE"}}))
    return d


def test_profile_codes_apply_only_to_that_retailer(data):
    vs = {v.deduction.deduction_id: v for v in
          evaluate(Dataset.load(data), profiles=load_profiles(data / "profiles"))}
    assert vs["D1"].deduction.code == "SHORT" and vs["D1"].verdict == "INVALID"
    assert vs["D2"].deduction.code == "LATE" and vs["D2"].rule == "LATE_ON_TIME"
    assert vs["D3"].rule == "UNKNOWN_CODE"  # X9 means nothing for Other Co


def test_profile_beats_global_code_map(data):
    vs = evaluate(Dataset.load(data), {"X9": "PRICE"}, load_profiles(data / "profiles"))
    by = {v.deduction.deduction_id: v.deduction.code for v in vs}
    assert by == {"D1": "SHORT", "D2": "LATE", "D3": "PRICE"}  # D3 falls back to global


def test_run_uses_profile_window_and_contact(data, tmp_path):
    out = tmp_path / "out"
    assert main(["run", "--data", str(data), "--out", str(out), "--as-of", "2026-09-05",
                 "--dispute-window", "30", "--codes", str(_codes(tmp_path)),
                 "--contacts", str(_contacts(tmp_path))]) == 0
    rows = {r["deduction_id"]: r for r in csv.DictReader(open(out / "verdicts.csv"))}
    assert rows["D1"]["dispute_deadline"] == "2026-09-11"  # profile: 10 days
    assert rows["D3"]["dispute_deadline"] == "2026-10-01"  # default: 30 days
    to = {p.stem: email.message_from_bytes(p.read_bytes(), policy=policy.default)["To"]
          for p in (out / "emails").glob("*.eml")}
    assert to["dispute_D1"] == "Claims <claims@acme.example>"  # profile contact
    assert to["dispute_D3"] == "ap@other.example"  # --contacts fallback
    assert "Retailer profiles    : 1 loaded, 2 of 3" in (out / "summary.txt").read_text()


def _codes(tmp_path):
    p = tmp_path / "codes.json"
    p.write_text(json.dumps({"X9": "SHORT"}))
    return p


def _contacts(tmp_path):
    p = tmp_path / "contacts.json"
    p.write_text(json.dumps({"Other Co": "ap@other.example"}))
    return p


def test_profiles_flag_overrides_default_dir(data, tmp_path):
    empty = tmp_path / "none"
    empty.mkdir()
    out = tmp_path / "out"
    assert main(["run", "--data", str(data), "--out", str(out), "--profiles", str(empty)]) == 0
    assert "0 loaded" in (out / "summary.txt").read_text()


@pytest.mark.parametrize("profile,msg", [
    ({"aliases": ["x"]}, "'name' is required"),
    ({"name": "A", "window": 5}, "unknown key"),
    ({"name": "A", "dispute_window_days": -1}, "whole number >= 0"),
    ({"name": "A", "dispute_window_days": "30"}, "whole number >= 0"),
    ({"name": "A", "contact": "nobody"}, "not a valid email"),
    ({"name": "A", "codes": {"S1": "REFUND"}}, "target must be one of"),
    ({"name": "A", "aliases": "B"}, "list of names"),
])
def test_invalid_profiles_rejected(tmp_path, profile, msg):
    (tmp_path / "a.json").write_text(json.dumps(profile))
    with pytest.raises(InputError, match=msg):
        load_profiles(tmp_path)


def test_alias_collision_and_bad_json(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"name": "A", "aliases": ["Shared"]}))
    (tmp_path / "b.json").write_text(json.dumps({"name": "B", "aliases": ["shared"]}))
    with pytest.raises(InputError, match="'shared' is claimed by both 'a.json' and 'b.json'"):
        load_profiles(tmp_path)
    (tmp_path / "b.json").write_text("{nope")
    with pytest.raises(InputError, match="b.json is not valid JSON"):
        load_profiles(tmp_path)


def test_missing_dir_means_no_profiles(tmp_path):
    assert len(load_profiles(tmp_path / "missing")) == 0
