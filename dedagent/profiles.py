"""Retailer profiles: one JSON file per retailer in <data>/profiles/ (or --profiles DIR).

    {
      "name": "Keystone Wholesale Club",
      "aliases": ["Keystone", "KWC"],
      "dispute_window_days": 21,
      "contact": "Deductions <deductions@keystone.example>",
      "codes": {"S01": "SHORT", "P10": "PRICE", "OT1": "LATE"}
    }

A deduction's customer matches a profile by name or alias; matching ignores case and
extra spaces. A matching profile overrides the global --codes, --contacts and
--dispute-window for that retailer's deductions; anything it leaves out falls back to
them. Only "name" is required.
"""
from __future__ import annotations

import json
from email.utils import parseaddr
from pathlib import Path

from dedagent.models import InputError

KEYS = {"name", "aliases", "dispute_window_days", "contact", "codes"}
TARGETS = {"SHORT", "PRICE", "LATE"}


def norm(name: str) -> str:
    return " ".join((name or "").lower().split())


class Profiles:
    def __init__(self, profiles: list[dict] | None = None):
        self.profiles = profiles or []
        self._index: dict[str, dict] = {}
        for p in self.profiles:
            for key in [p["name"], *p.get("aliases", [])]:
                k = norm(key)
                if k in self._index and self._index[k] is not p:
                    raise InputError(f"profiles: '{key}' is claimed by both "
                                     f"'{self._index[k]['_file']}' and '{p['_file']}'")
                self._index[k] = p

    def __len__(self) -> int:
        return len(self.profiles)

    def get(self, customer: str) -> dict | None:
        return self._index.get(norm(customer))

    def codes(self, customer: str) -> dict[str, str]:
        p = self.get(customer)
        return {k.strip().upper(): v.strip().upper()
                for k, v in (p or {}).get("codes", {}).items()}

    def window(self, customer: str, default: int) -> int:
        p = self.get(customer)
        return p.get("dispute_window_days", default) if p else default

    def contact(self, customer: str) -> str:
        p = self.get(customer)
        return (p or {}).get("contact", "")


def _validate(p, path: Path) -> dict:
    where = f"profile {path.name}"
    if not isinstance(p, dict):
        raise InputError(f"{where}: must contain a JSON object")
    unknown = set(p) - KEYS
    if unknown:
        raise InputError(f"{where}: unknown key(s) {sorted(unknown)}; allowed: {sorted(KEYS)}")
    if not isinstance(p.get("name"), str) or not p["name"].strip():
        raise InputError(f"{where}: 'name' is required")
    if not isinstance(p.get("aliases", []), list) or \
            not all(isinstance(a, str) and a.strip() for a in p.get("aliases", [])):
        raise InputError(f"{where}: 'aliases' must be a list of names")
    if "dispute_window_days" in p:
        w = p["dispute_window_days"]
        if not isinstance(w, int) or isinstance(w, bool) or w < 0:
            raise InputError(f"{where}: 'dispute_window_days' must be a whole number >= 0")
    if "contact" in p and "@" not in parseaddr(str(p["contact"]))[1]:
        raise InputError(f"{where}: 'contact' is not a valid email address")
    codes = p.get("codes", {})
    if not isinstance(codes, dict):
        raise InputError(f"{where}: 'codes' must be an object like {{\"S01\": \"SHORT\"}}")
    for src, dst in codes.items():
        if str(dst).strip().upper() not in TARGETS:
            raise InputError(f"{where}: code '{src}' maps to '{dst}'; target must be one of "
                             f"{', '.join(sorted(TARGETS))}")
    return {**p, "_file": path.name}


def load_profiles(directory: Path | None) -> Profiles:
    """Load every *.json in `directory`; a missing directory means no profiles."""
    if directory is None or not Path(directory).is_dir():
        return Profiles()
    out = []
    for path in sorted(Path(directory).glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise InputError(f"profile {path.name} is not valid JSON: {e}") from None
        out.append(_validate(raw, path))
    return Profiles(out)
