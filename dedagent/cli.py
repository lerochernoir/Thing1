"""dedagent command line.

  dedagent generate [--data DIR] [--seed 7] [-n 80]
  dedagent run      [--data DIR] [--out DIR] [--supplier NAME] [--columns JSON]
                    [--codes JSON] [--dispute-window DAYS] [--as-of DATE]
                    [--sender "NAME <EMAIL>"] [--contacts JSON]
  dedagent demo     generate + run in one step
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dedagent.models import Dataset, InputError, load_json_map, parse_date
from dedagent.report import format_summary, write_outputs
from dedagent.rules import evaluate
from dedagent.synth import generate


def _generate(args) -> None:
    counts = generate(Path(args.data), seed=args.seed, n_deductions=args.n)
    print(f"Wrote synthetic data to {args.data}: "
          + ", ".join(f"{k}={v}" for k, v in counts.items()))


def _run(args) -> None:
    ds = Dataset.load(Path(args.data), load_json_map(args.columns, "column map"))
    verdicts = evaluate(ds, load_json_map(args.codes, "code map"))
    s = write_outputs(verdicts, Path(args.out), args.supplier, args.dispute_window, args.as_of,
                      sender=args.sender or "",
                      contacts=load_json_map(args.contacts, "contacts map"))
    print(format_summary(s))
    print(f"Wrote {args.out}/verdicts.csv, summary.txt, summary.json, review_queue.csv, "
          f"{s['packets']} dispute packet(s) in {args.out}/packets/ and email draft(s) in "
          f"{args.out}/emails/")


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
        sp.add_argument("--columns", metavar="JSON",
                        help='column map file: {"invoices": {"Inv #": "invoice_id"}, ...}')
        sp.add_argument("--dispute-window", type=_window_arg, default=30, metavar="DAYS",
                        help="days from deduction date to dispute deadline (default: 30)")
        sp.add_argument("--as-of", metavar="DATE", type=_date_arg,
                        help="date to compute days-to-deadline from (default: today)")
        sp.add_argument("--sender", metavar='"NAME <EMAIL>"',
                        help="From address and signature for email drafts")
        sp.add_argument("--contacts", metavar="JSON",
                        help='customer -> deductions email: {"Northgate Grocers": "ap@..."}')
        sp.add_argument("--codes", metavar="JSON",
                        help='retailer code map file: {"S01": "SHORT", "PRC": "PRICE", ...}')

    g = sub.add_parser("generate", help="write synthetic input CSVs")
    add_data(g); add_gen(g)
    g.set_defaults(func=_generate)

    r = sub.add_parser("run", help="evaluate deductions and write outputs")
    add_data(r); add_run(r)
    r.set_defaults(func=_run)

    d = sub.add_parser("demo", help="generate synthetic data, then run")
    add_data(d); add_gen(d); add_run(d)
    d.set_defaults(func=lambda a: (_generate(a), _run(a)))

    args = p.parse_args(argv)
    try:
        args.func(args)
    except InputError as e:
        print(f"dedagent: error: {e}", file=sys.stderr)
        return 2
    return 0
