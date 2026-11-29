"""dedagent command line.

  dedagent generate [--data DIR] [--seed 7] [-n 80]
  dedagent run      [--data DIR] [--out DIR] [--supplier NAME] [--columns JSON]
                    [--codes JSON] [--dispute-window DAYS] [--as-of DATE]
                    [--sender "NAME <EMAIL>"] [--contacts JSON]
  dedagent demo     generate + run in one step
  dedagent record   DEDUCTION_ID won|partial|lost [--amount $] [--on DATE] [--note TEXT]
  dedagent record   --file RESULTS.csv
  dedagent stats    win rate and recovered $ from the outcome ledger
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dedagent import outcomes
from dedagent.models import Dataset, InputError, load_json_map, parse_amount, parse_date
from dedagent.profiles import load_profiles
from dedagent.report import format_summary, write_outputs
from dedagent.rules import evaluate
from dedagent.synth import generate


def _generate(args) -> None:
    counts = generate(Path(args.data), seed=args.seed, n_deductions=args.n)
    print(f"Wrote synthetic data to {args.data}: "
          + ", ".join(f"{k}={v}" for k, v in counts.items()))


def _profiles(args):
    return load_profiles(Path(args.profiles) if args.profiles else Path(args.data) / "profiles")


def _verdicts(args):
    ds = Dataset.load(Path(args.data), load_json_map(args.columns, "column map"))
    return evaluate(ds, load_json_map(args.codes, "code map"), _profiles(args))


def _run(args) -> None:
    verdicts = _verdicts(args)
    s = write_outputs(verdicts, Path(args.out), args.supplier, args.dispute_window, args.as_of,
                      sender=args.sender or "",
                      contacts=load_json_map(args.contacts, "contacts map"),
                      ledger=outcomes.load_ledger(Path(args.data)), profiles=_profiles(args))
    print(format_summary(s))
    print(s["priority_text"])
    print(outcomes.format_stats(s["outcomes"]))
    print(f"Wrote {args.out}/verdicts.csv, summary.txt, summary.json, review_queue.csv, "
          f"{s['packets']} dispute packet(s) in {args.out}/packets/ and email draft(s) in "
          f"{args.out}/emails/; filing order in {args.out}/priority.csv; outcome stats in "
          f"{args.out}/outcome_stats.csv")


def _record(args) -> None:
    verdicts = _verdicts(args)
    if args.file:
        if args.deduction_id or args.outcome:
            raise InputError("use either --file or DEDUCTION_ID OUTCOME, not both")
        rows = outcomes.import_file(Path(args.data), verdicts, Path(args.file))
        print(f"Recorded {len(rows)} outcome(s) from {args.file} into "
              f"{Path(args.data) / outcomes.LEDGER}")
        return
    if not (args.deduction_id and args.outcome):
        raise InputError("give DEDUCTION_ID and OUTCOME (won, partial, lost), or --file")
    try:
        amount = parse_amount(args.amount) if args.amount else None
    except Exception:
        raise InputError(f"--amount: expected a dollar amount, got '{args.amount}'") from None
    o = outcomes.record(Path(args.data), verdicts, args.deduction_id, args.outcome, amount,
                        args.on, args.note or "")
    print(f"Recorded {o.deduction_id}: {o.outcome}, ${o.recovered:,.2f} recovered "
          f"(ledger: {Path(args.data) / outcomes.LEDGER})")


def _stats(args) -> None:
    print(outcomes.format_stats(outcomes.stats(_verdicts(args),
                                               outcomes.load_ledger(Path(args.data)))), end="")


def _date_arg(value: str):
    try:
        return parse_date(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date '{value}' (use YYYY-MM-DD)") from None


def _window_arg(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        n = -1
    if n < 0:
        raise argparse.ArgumentTypeError(f"must be a whole number of days >= 0, got '{value}'")
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dedagent",
                                description="Rules-based retailer deduction triage.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_data(sp):
        sp.add_argument("--data", default="data", help="input CSV directory (default: data)")

    def add_gen(sp):
        sp.add_argument("--seed", type=int, default=7)
        sp.add_argument("-n", type=int, default=80, help="number of deductions")

    def add_run(sp):
        sp.add_argument("--out", default="out", help="output directory (default: out)")
        sp.add_argument("--supplier", default="Your Company, Inc.",
                        help="supplier name printed on dispute packets")
        add_input(sp)
        sp.add_argument("--dispute-window", type=_window_arg, default=30, metavar="DAYS",
                        help="days from deduction date to dispute deadline (default: 30)")
        sp.add_argument("--as-of", metavar="DATE", type=_date_arg,
                        help="date to compute days-to-deadline from (default: today)")
        sp.add_argument("--sender", metavar='"NAME <EMAIL>"',
                        help="From address and signature for email drafts")
        sp.add_argument("--contacts", metavar="JSON",
                        help='customer -> deductions email: {"Northgate Grocers": "ap@..."}')

    def add_input(sp):
        sp.add_argument("--columns", metavar="JSON",
                        help='column map file: {"invoices": {"Inv #": "invoice_id"}, ...}')
        sp.add_argument("--codes", metavar="JSON",
                        help='retailer code map file: {"S01": "SHORT", "PRC": "PRICE", ...}')
        sp.add_argument("--profiles", metavar="DIR",
                        help="retailer profile directory (default: <data>/profiles)")

    g = sub.add_parser("generate", help="write synthetic input CSVs")
    add_data(g); add_gen(g)
    g.set_defaults(func=_generate)

    r = sub.add_parser("run", help="evaluate deductions and write outputs")
    add_data(r); add_run(r)
    r.set_defaults(func=_run)

    d = sub.add_parser("demo", help="generate synthetic data, then run")
    add_data(d); add_gen(d); add_run(d)
    d.set_defaults(func=lambda a: (_generate(a), _run(a)))

    rec = sub.add_parser("record", help="record a dispute outcome in <data>/outcomes.csv")
    rec.add_argument("deduction_id", nargs="?")
    rec.add_argument("outcome", nargs="?", choices=outcomes.OUTCOMES)
    rec.add_argument("--amount", help="$ recovered (required for partial; won defaults to the "
                                      "disputable amount)")
    rec.add_argument("--on", type=_date_arg, metavar="DATE", help="date resolved (default today)")
    rec.add_argument("--note")
    rec.add_argument("--file", metavar="CSV", help="bulk import: deduction_id, outcome, "
                                                   "[recovered_amount], [recorded_on], [note]")
    add_data(rec); add_input(rec)
    rec.set_defaults(func=_record)

    st = sub.add_parser("stats", help="win rate and recovered $ from recorded outcomes")
    add_data(st); add_input(st)
    st.set_defaults(func=_stats)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except InputError as e:
        print(f"dedagent: error: {e}", file=sys.stderr)
        return 2
    return 0
