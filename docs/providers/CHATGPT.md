# Provider: ChatGPT manual

`chatgpt-manual` records only values you explicitly supply locally. It does not
access ChatGPT, browser profiles, cookies, email, API keys, or `auth.json`.
No plan price or token usage is inferred. This lane is **not a per-prompt
ChatGPT Plus invoice**; a subscription does not provide a per-prompt token
invoice, and usage limits should not be interpreted as a fixed token allowance.

```bash
python -m src.cli ingest chatgpt-manual --monthly-usd 9 --period 2024-01
python -m src.cli ingest chatgpt-manual --csv path/to/invoice.csv
```

The amount is an operator-supplied USD seat amount for the explicit `YYYY-MM`
period. The event has `grain=subscription_period`, `money_rail=subscription`,
and null tokens; repricing does not apply token rates to it.

The optional CSV must have a header and `date` (YYYY-MM-DD), `amount`,
`currency` (three-letter code), and `description` columns. An optional
`line_id` identifies a line across corrections to any of its fields. IDs must
be unique across your ChatGPT invoice lines, not merely within a file. Without
one, identity uses the date, description, and occurrence number among identical
date/description lines. Thus changing a date or description, or reordering
otherwise identical lines, can create different identities; supply stable
`line_id` values for corrections. Separate files with the same date and
description can also collide and overwrite a line; use distinct stable IDs
when importing such files. Re-imports upsert the same identity rather than
retaining historical versions. Descriptions are stored as labels: omit account
identifiers, prompts, and secrets. See the fully synthetic fixture
`tests/fixtures/chatgpt_invoice_sample.csv`.

Invoice lines use the separate `invoice_line` rail and null tokens. Amounts
remain in their supplied currency; only USD amounts enter USD totals, with no
currency conversion. Negative invoice amounts can represent adjustments.
Subscription seats and invoice lines may describe the same charge: compare
their separately labeled totals and do not add them as though they were distinct
expenses. They are also distinct from bank-settled cash, credits, and
rate-card estimates.
