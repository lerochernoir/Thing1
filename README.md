# dedagent

Rules-based deduction triage for small CPG suppliers. dedagent reads four CSVs
(deductions, invoices, purchase orders, proofs of delivery). It labels every
retailer deduction **INVALID / PARTIAL / VALID / NEEDS_REVIEW**, writes a PDF
dispute packet for each INVALID or PARTIAL one, and totals $ deducted against
$ disputable. No AI is involved: every verdict and dollar figure comes from
`dedagent/rules.py`.

## Install

Requires Python 3.10+.

```
pip install -e .            # installs the `dedagent` command (needs reportlab)
pip install -e ".[test]"    # plus pytest
```

Without installing: `pip install -r requirements.txt`, then use
`python3 -m dedagent ...`.

## Commands

```
dedagent demo                      # generate synthetic data, then run
dedagent generate [options]        # write synthetic input CSVs
dedagent run [options]             # evaluate deductions and write outputs
dedagent record ID won|partial|lost [--amount $] [--on DATE] [--note TEXT]
dedagent record --file RESULTS.csv # bulk-import outcomes
dedagent stats                     # win rate and recovered $ from recorded outcomes
```

| Flag | Commands | Default | Meaning |
|------|----------|---------|---------|
| `--data DIR` | all | `data` | Input CSV directory (written by `generate`) |
| `--seed N` | generate, demo | `7` | Random seed; the same seed gives byte-identical CSVs |
| `-n N` | generate, demo | `80` | Number of deductions to generate |
| `--out DIR` | run, demo | `out` | Output directory |
| `--supplier NAME` | run, demo | `Your Company, Inc.` | Supplier name printed on packets |
| `--columns JSON` | run, demo | none | Column map file (see [Real-world files](#real-world-files)) |
| `--codes JSON` | run, demo, record, stats | none | Global retailer code map file (see [Retailer codes](#retailer-codes)) |
| `--profiles DIR` | run, demo, record, stats | `<data>/profiles` | Retailer profile directory (see [Retailer profiles](#retailer-profiles)) |
| `--dispute-window DAYS` | run, demo | `30` | Days from deduction date to the dispute deadline |
| `--sender "NAME <EMAIL>"` | run, demo | none | From address and signature on email drafts |
| `--contacts JSON` | run, demo | none | Customer → deductions email map, used as the draft's To (see [Email drafts](#email-drafts)) |
| `--as-of DATE` | run, demo | today | Date that days-to-deadline is counted from |

Exit codes: `0` on success; `2` for bad input. Bad input prints a one-line
error that names the file, row and column, with no traceback.

```
$ dedagent run --data bad
dedagent: error: invoices.csv row 7, column 'unit_price': expected a dollar amount, got 'TBD'
```

## Rules

These are evaluated in order. The first match decides the verdict.

| # | Rule id | Condition | Verdict | Disputable |
|---|---------|-----------|---------|-----------|
| 1 | `DUPLICATE` | Same invoice + SKU + code + amount as an earlier deduction | INVALID | full amount |
| 2 | `UNKNOWN_CODE` | Code isn't SHORT / PRICE / LATE after `--codes` mapping | NEEDS_REVIEW | $0 |
| 3 | `MISSING_DOCS` | A required document is missing: SHORT needs invoice + POD; PRICE needs invoice + PO; LATE needs invoice + PO + POD, plus both dates | NEEDS_REVIEW | $0 |
| 4 | `SHORT_POD_CLEAN` | SHORT: POD qty signed ≥ qty billed on every line, with no exceptions | INVALID | full amount |
| 5 | `SHORT_OVERCLAIM` | SHORT: POD shows a shortage with no exceptions, and the deduction > Σ(short qty × invoice unit price) | PARTIAL | the excess |
| 6 | `SHORT_SUPPORTED` | SHORT: otherwise (the claim is within the documented shortage, or the POD notes exceptions) | VALID | $0 |
| 7 | `PRICE_AT_OR_BELOW_PO` | PRICE: invoice unit price ≤ PO agreed cost on every line | INVALID | full amount |
| 8 | `PRICE_OVERCLAIM` | PRICE: deduction > Σ((invoice price − PO cost) × qty billed) over the overbilled lines | PARTIAL | the excess |
| 9 | `PRICE_ABOVE_PO` | PRICE: otherwise (the claim is within the documented overcharge) | VALID | $0 |
| 10 | `LATE_ON_TIME` | LATE: every line delivered on or before its must-arrive-by date | INVALID | full amount |
| 11 | `LATE_CONFIRMED` | LATE: some line delivered after its must-arrive-by date | VALID | $0 |

- The first occurrence of a duplicated deduction is judged on its merits; only
  later re-takes are flagged as duplicates.
- **Multi-SKU:** a deduction with a `sku` is judged on that invoice line alone.
  A deduction without one is judged across every line of the invoice.
- A POD exception (damage, refusal) makes a shortage impossible to quantify,
  so the claim counts as supported.

## Input schemas

Columns in `[brackets]` are optional. Any other columns are ignored.

**deductions.csv**: deduction_id, invoice_id, deduction_code, amount,
[customer], [sku], [deduction_date], [memo]

**invoices.csv**: one row per invoice line: invoice_id, po_number,
qty_billed, unit_price, [customer], [sku], [invoice_date], [invoice_total]

**purchase_orders.csv**: one row per PO line: po_number, agreed_unit_cost,
must_arrive_by, [customer], [sku], [qty_ordered]

**pods.csv**: one row per delivered line: invoice_id, delivered_date,
qty_signed, [pod_id], [sku], [exceptions], [signed_by]

How the files join:

- Invoices link to POs through `po_number`.
- PODs and deductions link to invoices through `invoice_id`.
- Lines match on `sku`.
- Single-SKU files can leave `sku` off PODs and deductions; a lone row then
  matches.

Validation rejects these with a file/row/column error:

- missing files or columns
- blank IDs
- non-numeric amounts or quantities
- negative or fractional quantities
- unparseable dates
- duplicate deduction IDs or duplicate (id, sku) document lines

### Real-world files

- Headers are matched case-, space- and punctuation-insensitively, so
  `Invoice ID` = `invoice_id`.
- Amounts may include `$`, thousands separators and `(1,234.00)` accounting
  negatives.
- Deduction amounts are read as magnitudes, so remittances that show
  deductions as negatives work.
- Dates may be `YYYY-MM-DD`, `MM/DD/YYYY`, `M/D/YY`, `YYYY/MM/DD` or
  `MM-DD-YYYY`.
- For other header names, pass `--columns` a JSON file that maps source
  headers to canonical names for each file:

```json
{
  "deductions": {"Deduction #": "deduction_id", "Inv #": "invoice_id"},
  "pods": {"Inv #": "invoice_id", "Delivered": "delivered_date"}
}
```

### Retailer profiles

Put one JSON file per retailer in `<data>/profiles/`, or pass `--profiles DIR`.
Only `name` is required:

```json
{
  "name": "Keystone Wholesale Club",
  "aliases": ["Keystone", "KWC"],
  "dispute_window_days": 21,
  "contact": "Deductions <deductions@keystone.example>",
  "codes": {"S01": "SHORT", "P10": "PRICE", "OT1": "LATE"}
}
```

- **Matching:** a deduction's `customer` matches a profile by name or alias,
  ignoring case and extra spaces.
- **What a profile controls for that retailer's deductions:**
  - its `codes` are applied before the global `--codes`
  - its `dispute_window_days` replaces `--dispute-window`
  - its `contact` becomes the email draft's To, ahead of `--contacts`
- **Fallback:** anything a profile leaves out uses the global flags.
- **Validation:** unknown keys, bad windows, invalid emails, wrong code
  targets, and aliases claimed by two profiles are all rejected with the file
  name.
- **Demo data:** the demo ships six fictional profiles. Keystone and Harborview
  use their own codes (`S01`, `OTIF`, …), so without their profiles those
  deductions would be NEEDS_REVIEW.

### Retailer codes

Retailers use their own codes. Map them with `--codes` (keys and targets are
case-insensitive, and targets must be SHORT, PRICE or LATE):

```json
{"S01": "SHORT", "SHRT": "SHORT", "P10": "PRICE", "OTIF": "LATE"}
```

Unmapped codes stay NEEDS_REVIEW. The original code is kept in
`verdicts.csv` (`retailer_code`) and shown on packets.

## Outputs (`--out`, default `out/`)

| File | Contents |
|------|----------|
| `verdicts.csv` | One row per deduction: verdict, rule, reason, disputable amount, duplicate_of, dispute deadline and days left (negative = past), plus the recorded outcome and $ recovered |
| `priority.csv` | Open disputes in filing order, with expected recovery and the history it is based on (see [Filing priority](#filing-priority)) |
| `outcome_stats.csv` | Win rate and recovered $ per customer × code (see [Dispute outcomes](#dispute-outcomes)) |
| `emails/dispute_<id>.eml` | One ready-to-send email draft per open dispute (no outcome recorded yet), with the PDF attached (see [Email drafts](#email-drafts)) |
| `packets/dispute_<id>.pdf` | One per INVALID/PARTIAL deduction: deduction details, amount disputed, deadline, finding, evidence, supporting invoice/PO/POD lines, remittance request |
| `review_queue.csv` | NEEDS_REVIEW deductions, largest first, with exactly what is needed (e.g. `POD for invoice INV-020317 (SKU BAK-GFB-08)`, `rule for code PROMO`) |
| `summary.txt` / `summary.json` | Totals by verdict, code and customer; packet count; number past the deadline; review queue size |

Dispute deadline = deduction date + `--dispute-window` days.

### Email drafts

Each INVALID or PARTIAL deduction gets a `.eml` draft. It opens as an
editable draft in Outlook, Apple Mail and Thunderbird; review it, then send.
The draft contains:

- **Subject:** `Dispute: deduction <id> / invoice <inv> - $<amount>` (`Partial dispute: ...` for PARTIAL)
- **Body:** the deduction, the rule's finding, the evidence lines, and the request: reverse in full, or accept the documented part and reverse the rest. It also notes the deadline when it hasn't passed.
- **Attachment:** the matching PDF packet.
- **To:** taken from `--contacts`; customer names match regardless of case and spacing. Without a match, To is left blank.

```json
{"Northgate Grocers": "deductions@northgate.example", "Harborview Foods": "ap@harborview.example"}
```

The text is a fixed template filled from the rule output. No AI is involved.

## Dispute outcomes

Record what each retailer did with a dispute. Over time this builds a win-rate
history by retailer, code and rule. That history is the data the product's
value compounds on.

```
dedagent record DED-90053 partial --amount 40 --note "check 4411"
dedagent record DED-90014 won             # defaults to the rule's disputable $
dedagent record DED-90006 lost
dedagent record --file results.csv        # deduction_id, outcome, [recovered_amount], [recorded_on], [note]
dedagent stats
```

- **The ledger** is `<data>/outcomes.csv`, and it is append-only. If a
  deduction has several rows, the newest one counts. To correct an outcome,
  record it again; the history is kept.
- **Checks:**
  - `partial` needs `--amount` below the disputed amount.
  - `lost` is always $0.
  - `won` defaults to the disputable amount. It needs `--amount` if the rules
    found nothing disputable.
  - Unknown deduction IDs are rejected.
  - A bulk import is validated in full before any row is written.
- **What `run` does with it:**
  - Adds an outcomes section to `summary.txt` and `summary.json`.
  - Writes `outcome_stats.csv`.
  - Fills the `outcome` and `recovered_amount` columns in `verdicts.csv`.
  - Skips email drafts for disputes that are already resolved.
  - Counts only open disputes as past deadline.
- **Win rate** = (won + partial) ÷ resolved. **Recovery rate** = $ recovered ÷
  $ disputed on resolved disputes.
- **Demo data:** `generate` writes a simulated ledger. It resolves about 55%
  of disputes, with win chances driven by rule and retailer. These are
  illustrative numbers, not market data.

## Filing priority

`run` ranks every open dispute (disputable and no outcome recorded yet) and
writes `priority.csv`, with the top 10 in the summary.

- **Expected recovery** = disputable $ × expected recovery rate.
- **Where the rate comes from:** recovered $ ÷ disputed $ on resolved
  disputes, taken from the most specific group with at least 5 of them:
  1. this customer and rule
  2. the rule
  3. the customer
  4. everything resolved
  5. a 50% default

  `rate_basis` says which group was used and how many disputes it rests on.
- **Order:** tiers first, then expected recovery, highest first.

  | Tier | Meaning |
  |---|---|
  | **DUE SOON** | Deadline within 7 days |
  | **OPEN** | Deadline further out, or unknown |
  | **OVERDUE** | Deadline passed. Still listed, because some retailers accept late disputes |

- **Accuracy:** the ranking gets better as `dedagent record` adds outcomes.
  With an empty ledger every dispute uses the default rate, so the order is
  simply by deadline and amount.

## Worked example

Synthetic seed-7 data (80 deductions, fictional retailers, 30% multi-SKU
orders) is committed in `data/`:

```
$ dedagent run --as-of 2026-11-29
DEDUCTION SUMMARY
==============================================================
Deductions evaluated : 80
$ deducted           : $   15,862.03
$ disputable         : $    5,853.57  (36.9%)
Dispute packets      : 41 (15 open disputes past their deadline as of 2026-11-29; default window 30 days)
Retailer profiles    : 6 loaded, 80 of 80 deductions matched
Email drafts         : 18 in emails/ for open disputes (16 with a recipient)
Review queue         : 15 deduction(s) in review_queue.csv

By verdict       count         deducted       disputable
--------------------------------------------------------------
  INVALID           32   $    4,858.11   $    4,858.11
  PARTIAL            9   $    2,964.39   $      995.46
  VALID             24   $    3,149.13   $        0.00
  NEEDS_REVIEW      15   $    4,890.40   $        0.00

By code          count         deducted       disputable
--------------------------------------------------------------
  COMPLIANCE         2   $      701.47   $        0.00
  DUPLICATE          5   $      452.61   $      452.61
  LATE              21   $    3,121.98   $      899.25
  MDF                2   $       78.63   $        0.00
  PRICE             20   $    5,827.15   $    3,425.25
  PROMO              3   $    1,704.94   $        0.00
  SHORT             24   $    3,667.29   $    1,076.46
  SPOIL              3   $      307.96   $        0.00

By customer                count       deducted     disputable
--------------------------------------------------------------
  Keystone Wholesale Club     20 $    4,682.83 $    1,746.96
  Northgate Grocers            9 $    2,549.30 $    1,161.17
  Harborview Foods            18 $    3,389.35 $      959.89
  Prairie Fresh Markets       12 $    1,772.60 $      728.36
  BlueRiver Supermarkets      13 $    2,213.46 $      683.53
  Summit Natural Co-op         8 $    1,254.49 $      573.66

FILING PRIORITY
==============================================================
Open disputes        : 18, expected recovery $2,348.65
  DUE SOON 0 ($0.00); OPEN 3 ($436.34); OVERDUE 15 ($1,912.31)

  # tier     deduction  customer            rule                   expected  days
--------------------------------------------------------------------------------
  1 OPEN     DED-90054  Summit Natural Co-o PRICE_AT_OR_BELOW_PO $   347.92    22
  2 OPEN     DED-90066  Harborview Foods    PRICE_OVERCLAIM      $    55.08    29
  3 OPEN     DED-90034  Prairie Fresh Marke LATE_ON_TIME         $    33.34    10
  4 OVERDUE  DED-90057  Keystone Wholesale  PRICE_AT_OR_BELOW_PO $   494.25   -82
  5 OVERDUE  DED-90020  Harborview Foods    PRICE_OVERCLAIM      $   305.35   -58
  6 OVERDUE  DED-90027  Prairie Fresh Marke LATE_ON_TIME         $   220.54   -44
  7 OVERDUE  DED-90031  Harborview Foods    LATE_ON_TIME         $   148.38   -89
  8 OVERDUE  DED-90007  BlueRiver Supermark PRICE_AT_OR_BELOW_PO $   133.92   -16
  9 OVERDUE  DED-90061  Keystone Wholesale  PRICE_OVERCLAIM      $   116.28   -66
 10 OVERDUE  DED-90068  Harborview Foods    LATE_ON_TIME         $    95.58    -6
    ... 8 more in priority.csv

DISPUTE OUTCOMES
==============================================================
Resolved             : 23  (won 16, partial 4, lost 3)
Win rate             : 87.0%
$ disputed (resolved): $    3,330.44
$ recovered          : $    2,902.29  (87.1%)
Still open           : 18 dispute(s), $2,523.13

By customer                  n     win      disputed     recovered
------------------------------------------------------------------
  Northgate Grocers          5 100.0% $    1,161.17 $    1,080.53
  Keystone Wholesale Club    5 100.0% $      948.72 $      815.73
  BlueRiver Supermarkets     4 100.0% $      491.55 $      491.55
  Harborview Foods           3  66.7% $      263.58 $      234.70
  Prairie Fresh Markets      4  50.0% $      334.30 $      148.66
  Summit Natural Co-op       2 100.0% $      131.12 $      131.12

By code                      n     win      disputed     recovered
------------------------------------------------------------------
  PRICE                      7 100.0% $    1,591.86 $    1,469.23
  LATE                       8 100.0% $      742.47 $      742.47
  SHORT                      8  62.5% $      996.11 $      690.59

By rule                      n     win      disputed     recovered
------------------------------------------------------------------
  PRICE_AT_OR_BELOW_PO       5 100.0% $    1,344.06 $    1,302.07
  SHORT_POD_CLEAN            5  80.0% $      861.29 $      617.79
  DUPLICATE                  4 100.0% $      413.86 $      413.86
  LATE_ON_TIME               5 100.0% $      401.41 $      401.41
  PRICE_OVERCLAIM            2 100.0% $      247.80 $      167.16
  SHORT_OVERCLAIM            2   0.0% $       62.02 $        0.00
```

Sample rows:

```
# verdicts.csv
DED-90053,Keystone Wholesale Club,INV-020380,,PRICE,P10,231.40,PARTIAL,53.40,PRICE_OVERCLAIM,
  Invoiced above PO cost: $15.64 > PO $14.75. Documented overcharge is $178.00; deduction of $231.40 exceeds it by $53.40.,,2026-08-21,-100,,
DED-90014,Harborview Foods,INV-020287,,SHORT,SHRT,144.38,PARTIAL,28.88,SHORT_OVERCLAIM,
  POD confirms shortage of 5 x $23.10 = $115.50; deduction of $144.38 exceeds it by $28.88.,,2026-09-27,-63,lost,0.00
# review_queue.csv
DED-90023,Northgate Grocers,INV-020338,SNK-JRK-10,PROMO,713.34,2026-10-29,UNKNOWN_CODE,rule for code PROMO
```

## Tests

```
python3 -m pytest dedagent/tests -v
```

CI (`.github/workflows/tests.yml`) runs the full suite on Python 3.10–3.13.
