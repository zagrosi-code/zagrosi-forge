---
paths:
  - src/shop/**
---
# 2. Tax is computed per order line

Status: Accepted

## Context

Auditors reconcile tax line by line against till receipts, which tax each line.

## Decision

Compute each order line's tax as `quantity * unit_cents * rate_bp / 10000`, rounded
to whole cents half to even (banker's rounding) with exact integer arithmetic, then
add the line taxes. Never compute tax on an order subtotal, and never round half up.

## Consequences

An order's tax can differ by a cent from tax computed on its subtotal. That is
intended; reports must use the per-line sum.
