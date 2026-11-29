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
```

| Flag | Commands | Default | Meaning |
|------|----------|---------|---------|
| `--data DIR` | all | `data` | Input CSV directory (written by `generate`) |
| `--seed N` | generate, demo | `7` | Random seed; the same seed gives byte-identical CSVs |
| `-n N` | generate, demo | `80` | Number of deductions to generate |
| `--out DIR` | run, demo | `out` | Output directory |
| `--supplier NAME` | run, demo | `Your Company, Inc.` | Supplier name printed on packets |
| `--columns JSON` | run, demo | none | Column map file (see [Real-world files](#real-world-files)) |
| `--codes JSON` | run, demo | none | Retailer code map file (see [Retailer codes](#retailer-codes)) |
| `--dispute-window DAYS` | run, demo | `30` | Days from deduction date to the dispute deadline |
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
| 8 | `PRICE_ABOVE_PO` | PRICE: some line is invoiced above PO cost | VALID | $0 |
| 9 | `LATE_ON_TIME` | LATE: every line delivered on or before its must-arrive-by date | INVALID | full amount |
| 10 | `LATE_CONFIRMED` | LATE: some line delivered after its must-arrive-by date | VALID | $0 |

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
| `verdicts.csv` | One row per deduction: verdict, rule, reason, disputable amount, duplicate_of, dispute deadline and days left (negative = past) |
| `packets/dispute_<id>.pdf` | One per INVALID/PARTIAL deduction: deduction details, amount disputed, deadline, finding, evidence, supporting invoice/PO/POD lines, remittance request |
| `review_queue.csv` | NEEDS_REVIEW deductions, largest first, with exactly what is needed (e.g. `POD for invoice INV-020317 (SKU BAK-GFB-08)`, `rule for code PROMO`) |
| `summary.txt` / `summary.json` | Totals by verdict, code and customer; packet count; number past the deadline; review queue size |

Dispute deadline = deduction date + `--dispute-window` days.

## Worked example

Synthetic seed-7 data (80 deductions, fictional retailers, 30% multi-SKU
orders) is committed in `data/`:

```
$ dedagent run --as-of 2026-11-29
DEDUCTION SUMMARY
==============================================================
Deductions evaluated : 80
$ deducted           : $   16,530.75
$ disputable         : $    5,833.94  (35.3%)
Dispute packets      : 35 (25 past the 30-day deadline as of 2026-11-29)
Review queue         : 14 deduction(s) in review_queue.csv

By verdict       count         deducted       disputable
--------------------------------------------------------------
  INVALID           32   $    5,569.80   $    5,569.80
  PARTIAL            3   $      717.54   $      264.14
  VALID             31   $    6,772.32   $        0.00
  NEEDS_REVIEW      14   $    3,471.09   $        0.00

By code          count         deducted       disputable
--------------------------------------------------------------
  COMPLIANCE         1   $      378.63   $        0.00
  DUPLICATE          5   $      976.54   $      976.54
  LATE              14   $    1,650.49   $      727.65
  MDF                3   $      245.79   $        0.00
  PRICE             23   $    7,387.61   $    2,116.14
  PROMO              2   $      714.32   $        0.00
  SHORT             30   $    5,048.22   $    2,013.61
  SPOIL              2   $      129.15   $        0.00

By customer                count       deducted     disputable
--------------------------------------------------------------
  Keystone Wholesale Club     24 $    5,352.16 $    2,018.14
  BlueRiver Supermarkets      15 $    2,707.05 $    1,285.93
  Northgate Grocers            6 $    1,340.48 $      827.92
  Summit Natural Co-op        11 $    2,673.17 $      749.97
  Prairie Fresh Markets       14 $    3,005.89 $      550.19
  Harborview Foods            10 $    1,452.00 $      401.79
```

Sample rows:

```
# verdicts.csv
DED-90070,Summit Natural Co-op,INV-020350,,SHORT,SHORT,402.10,PARTIAL,201.05,SHORT_OVERCLAIM,
  POD confirms shortage of 5 x $40.21 = $201.05; deduction of $402.10 exceeds it by $201.05.,,2026-08-31,-90
# review_queue.csv
DED-90039,Prairie Fresh Markets,INV-020278,,PROMO,681.16,2026-11-05,UNKNOWN_CODE,rule for code PROMO
```

## Tests

```
python3 -m pytest dedagent/tests -v
```

CI (`.github/workflows/tests.yml`) runs the full suite on Python 3.10–3.13.
