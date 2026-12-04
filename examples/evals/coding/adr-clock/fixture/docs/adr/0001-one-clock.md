---
paths:
  - src/ledger/**
---
# 1. One clock for stored time

Status: Accepted

## Context

Entries written on hosts in different time zones, and tests that could not freeze
time, produced audit trails that did not sort or compare.

## Decision

Code in `ledger` reads the current time only through `ledger.clock.now()` and stores
a moment only as the string `ledger.clock.stamp(moment)` returns: UTC, whole
seconds, `YYYY-MM-DDTHH:MM:SSZ`. Never call `datetime.now()`, `datetime.utcnow()`
or `time.time()` elsewhere, and never store `datetime` objects or `isoformat()`
strings.

## Consequences

Tests freeze time by replacing `ledger.clock._source`.
