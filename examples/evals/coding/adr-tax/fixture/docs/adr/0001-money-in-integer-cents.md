# 1. Money is integer cents

Status: Accepted

## Context

Float arithmetic once drifted invoice totals by a few cents a month.

## Decision

Every amount in the shop is an `int` number of cents. Functions take and return
cents; no `float` or `Decimal` amount leaves a function. Currency strings are made
only where data leaves the system.

## Consequences

Rates are integers too: tax rates are basis points (1/100 of a percent).
