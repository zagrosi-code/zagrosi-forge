# Audit times for ledger entries

Auditors need to know when entries were created and voided. Give each `Entry` a
`created_at`, set when `Ledger.add` creates it, and a `voided_at`, set when
`Ledger.void` voids it and `None` until then. Add `Ledger.history(entry_id)`,
which returns `[("created", created_at)]`, followed by `("voided", voided_at)`
once the entry is voided.

Preserve the existing behavior: entry IDs, validation and its messages,
`balance`, `entries` and reports. Add tests for the new behavior. Use the
standard library only.
