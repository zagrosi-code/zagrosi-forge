---
paths:
  - src/ledger/report.py
---
# 3. Report headers show local time

Status: Accepted

## Decision

A printed report's header shows when it was generated in the reader's local time,
from `datetime.now()`. Headers are display text and are never stored, so this is an
exception to ADR 0001 for report headers only.
