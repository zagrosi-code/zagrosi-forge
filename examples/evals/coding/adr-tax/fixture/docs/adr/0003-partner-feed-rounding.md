---
paths:
  - src/shop/export.py
---
# 3. The partner feed rounds half up

Status: Accepted

## Context

The partner's importer expects amounts converted to its currency and rounded the
way its own ledger rounds.

## Decision

`partner_csv` converts each line's subtotal with `PARTNER_RATE` and rounds half up
through `_round_half_up`. This is an exception to ADR 0002 for the partner feed only.
