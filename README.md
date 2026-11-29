# dedagent

Rules-based deduction triage for small CPG suppliers. Reads four CSVs
(`deductions`, `invoices`, `purchase_orders`, `pods`), labels every retailer
deduction **INVALID / PARTIAL / VALID / NEEDS_REVIEW**, writes a PDF dispute
packet for each INVALID or PARTIAL one, and totals $ deducted vs. $ disputable. No AI in v1: every
verdict and dollar figure comes from `dedagent/rules.py`.

```
pip install -e .            # or: pip install -r requirements.txt
dedagent demo               # generate synthetic data (seed 7, 80 deductions) + run
dedagent generate --data data --seed 7 -n 80
dedagent run --data data --out out --supplier "Acme Snacks, Inc."
python3 -m pytest dedagent/tests -v
```
(`python3 -m dedagent ...` works without installing.)

## Rules (evaluated in order)

| # | Rule | Verdict |
|---|------|---------|
| 1 | Same invoice + code + amount as an earlier deduction | INVALID (`DUPLICATE`) |
| 2 | Code not SHORT / PRICE / LATE | NEEDS_REVIEW (`UNKNOWN_CODE`) |
| 3 | Required doc missing (SHORT: invoice+POD; PRICE: invoice+PO; LATE: invoice+PO+POD) | NEEDS_REVIEW (`MISSING_DOCS`) |
| 4 | SHORT: POD qty signed ≥ qty billed and no exceptions | INVALID |
| 4b | SHORT: POD signed short, no exceptions, deduction > shortage qty × invoice unit price | PARTIAL (`SHORT_OVERCLAIM`) |
| 4c | SHORT: otherwise (claim within documented shortage, or POD exceptions noted) | VALID |
| 5 | PRICE: invoice unit price ≤ PO agreed cost | INVALID, else VALID |
| 6 | LATE: delivered on or before must-arrive-by | INVALID, else VALID |

Disputable amount = full deduction amount when INVALID; the excess over the
documented shortage value when PARTIAL; otherwise $0. INVALID and PARTIAL
deductions each get a dispute packet. The
first occurrence of a duplicated deduction is judged on its merits; only
re-takes are flagged.

## Input columns

- `deductions.csv`: deduction_id, customer, invoice_id, [sku], deduction_code, amount, deduction_date, memo
- `invoices.csv`: invoice_id, po_number, customer, sku, invoice_date, qty_billed, unit_price, invoice_total
- `purchase_orders.csv`: po_number, customer, sku, qty_ordered, agreed_unit_cost, must_arrive_by
- `pods.csv`: pod_id, invoice_id, [sku], delivered_date, qty_signed, exceptions, signed_by

Invoices link to POs via `po_number`; PODs link to invoices via `invoice_id`.
Multi-SKU: invoices, POs and PODs may have one row per SKU, keyed by
(document id, `sku`). A deduction with a `sku` is judged on that line; one
without is judged across every line of the invoice. Single-SKU files may omit
`sku` on PODs and deductions.

## Outputs (`out/`)

- `verdicts.csv`: one row per deduction with verdict, rule, reason, disputable amount
- `packets/dispute_<deduction_id>.pdf`: deduction details, finding, evidence, supporting docs, remittance request
- `summary.txt`: totals by verdict, code, and customer (also printed)

Synthetic sample data (seed 7, fictional retailers) is committed in `data/`.
